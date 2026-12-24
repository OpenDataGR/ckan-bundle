"""Direct HTTP(S) downloads pinned to public DNS answers, one hop at a time."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import ipaddress
import os
import socket
import ssl
from urllib.parse import urljoin, urlsplit

import requests
import urllib3
from requests.structures import CaseInsensitiveDict

from . import preview


class UnsafeProxyUrl(ValueError):
    def __init__(self, reason, host=None, port=None):
        super().__init__(reason)
        self.host = host
        self.port = port


def public_addresses(host, port, blocked_networks=()):
    try:
        answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM,
                                     proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError) as error:
        raise requests.ConnectionError("Resource hostname lookup failed") from error

    addresses = []
    for _, _, _, _, sockaddr in answers:
        ip = ipaddress.ip_address(sockaddr[0])
        if isinstance(ip, ipaddress.IPv6Address):
            if ip.is_site_local or ip.sixtofour or ip.teredo:
                raise UnsafeProxyUrl("non-public or transition address", host, port)
            ip = ip.ipv4_mapped or ip
        if (not ip.is_global or ip.is_multicast or ip.is_reserved
                or ip.is_loopback or ip.is_link_local
                or any(ip in network for network in blocked_networks)):
            raise UnsafeProxyUrl("non-public or restricted address", host, port)
        if str(ip) not in addresses:
            addresses.append(str(ip))
    if not addresses:
        raise requests.ConnectionError("Resource hostname has no addresses")
    return addresses


def _prepare(method, url):
    try:
        parts = urlsplit(url)
        if (parts.scheme not in ("http", "https") or not parts.hostname
                or parts.username is not None or "\\" in parts.netloc
                or "%" in parts.hostname or parts.port == 0 or parts.netloc.endswith(":")
                or any(ord(char) < 32 or ord(char) == 127 for char in url)):
            raise ValueError
        return requests.Request(method, url).prepare()
    except (TypeError, ValueError, requests.RequestException) as error:
        raise UnsafeProxyUrl("invalid HTTP(S) URL") from error


def _open(method, prepared, timeout, headers, blocked_networks, deadline):
    parts = urlsplit(prepared.url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    addresses = public_addresses(parts.hostname, port, blocked_networks)
    # The pool connects to a numeric address. Host, SNI and certificate
    # verification use the original hostname, including on each redirect.
    for index, address in enumerate(addresses):
        attempt_timeout = deadline.cap(timeout) if deadline else timeout
        pool = _connection_pool(parts, address, port)
        try:
            raw = pool.urlopen(method, prepared.path_url,
                               headers={**headers, "Host": parts.netloc},
                               timeout=attempt_timeout, retries=False, redirect=False,
                               preload_content=False)
            response = requests.Response()
            response.raw = raw
            response.headers = CaseInsensitiveDict(raw.headers)
            response.status_code = raw.status
            response.reason = raw.reason
            response.url = prepared.url
            response.request = prepared
            return pool, response
        except (urllib3.exceptions.HTTPError, OSError) as error:
            pool.close()
            if index == len(addresses) - 1:
                if (isinstance(error, urllib3.exceptions.TimeoutError)
                        and not isinstance(error, urllib3.exceptions.NewConnectionError)):
                    raise requests.Timeout("Upstream timed out") from error
                raise requests.ConnectionError("Upstream connection failed") from error


def _connection_pool(parts, address, port):
    if parts.scheme == "http":
        return urllib3.HTTPConnectionPool(address, port)

    ca = (os.environ.get("REQUESTS_CA_BUNDLE")
          or os.environ.get("CURL_CA_BUNDLE") or requests.certs.where())
    ca_option = "ca_cert_dir" if os.path.isdir(ca) else "ca_certs"
    return urllib3.HTTPSConnectionPool(
        address, port, server_hostname=parts.hostname,
        assert_hostname=parts.hostname, cert_reqs=ssl.CERT_REQUIRED,
        **{ca_option: ca})


class _ForwardSession(requests.Session):
    # Session.send otherwise reads redirect bodies to build Response.next even
    # with allow_redirects=False. Redirect handling belongs to this transport.
    def resolve_redirects(self, *args, **kwargs):
        return iter(())


@contextmanager
def direct_request(method, url, *, timeout, headers, blocked_networks=(),
                   allowed_host_ports=(), deadline=None, target=None, proxy=None):
    if method not in ("GET", "HEAD"):
        raise ValueError("Resource downloads support only GET and HEAD")
    visited = set()
    with ExitStack() as request_scope:
        session = request_scope.enter_context(_ForwardSession()) if proxy else None
        for _ in range(requests.models.DEFAULT_REDIRECT_LIMIT + 1):
            prepared = _prepare(method, url)
            parts = urlsplit(prepared.url)
            port = parts.port or (443 if parts.scheme == "https" else 80)
            if target:
                target(parts.hostname, port)
            preview.check_port(parts.hostname, port, allowed_host_ports)
            if deadline:
                deadline.remaining()
            if prepared.url in visited:
                raise UnsafeProxyUrl("redirect loop", parts.hostname, port)
            visited.add(prepared.url)
            with ExitStack() as hop:
                if session is not None:
                    response = session.request(
                        method, prepared.url, headers=headers, stream=True,
                        timeout=deadline.cap(timeout) if deadline else timeout,
                        proxies={"http": proxy, "https": proxy}, allow_redirects=False,
                    )
                else:
                    pool, response = _open(method, prepared, timeout, headers,
                                           blocked_networks, deadline)
                    hop.callback(pool.close)
                hop.enter_context(response)
                if not response.is_redirect:
                    yield response
                    return
                try:
                    url = urljoin(prepared.url, response.headers["Location"])
                except ValueError as error:
                    raise UnsafeProxyUrl("invalid redirect", parts.hostname, port) from error
    raise UnsafeProxyUrl("too many redirects", parts.hostname, port)


def fetch_preview(deadline, target, *, url, timeout, headers, blocked_networks,
                  allowed_host_ports, proxy, max_file_size, chunk_size, inspection=None):
    def fetch(method):
        if inspection:
            inspection.upstream(method)
        return direct_request(
            method, url, timeout=timeout, headers=headers, deadline=deadline,
            blocked_networks=blocked_networks, allowed_host_ports=allowed_host_ports,
            target=target, proxy=proxy,
        )

    def check_size(response):
        try:
            length = int(response.headers.get("content-length", ""))
        except (ValueError, TypeError):
            return
        if length > max_file_size:
            raise preview.PreviewError(409, "Content is too large to be proxied.")

    try:
        with fetch("HEAD") as response:
            if inspection:
                inspection.upstream("HEAD", response.status_code)
            if response.status_code not in (400, 403, 405):
                response.raise_for_status()
                check_size(response)
        with fetch("GET") as response:
            if inspection:
                inspection.upstream("GET", response.status_code)
            response.raise_for_status()
            check_size(response)
            body = bytearray()
            for chunk in response.iter_content(chunk_size):
                deadline.remaining()
                if len(body) + len(chunk) >= max_file_size:
                    raise preview.PreviewError(409, "Content is too large to be proxied.")
                body.extend(chunk)
            return response.headers.get("content-type", "application/octet-stream"), None, body
    except UnsafeProxyUrl as exc:
        raise preview.PreviewError(409, "Invalid URL or disallowed resource destination.",
                                   reason=str(exc)) from exc
    except requests.HTTPError as exc:
        raise preview.PreviewError(409, "Server responded with %s." % exc.response.status_code) from exc
    except requests.Timeout as exc:
        raise preview.PreviewError(504, "Upstream request timed out.") from exc
    except requests.RequestException as exc:
        if exc.args and isinstance(exc.args[0], urllib3.exceptions.ReadTimeoutError):
            raise preview.PreviewError(504, "Upstream request timed out.") from exc
        raise preview.PreviewError(502, "Upstream connection error.") from exc
