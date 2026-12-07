"""Public-resource transport policy, using synthetic DNS and no network."""
from io import BytesIO
import socket
import ssl
from unittest.mock import patch

import pytest
import requests
import urllib3

from ckanext.resourceproxy import safe_http


def dns_answers(*addresses):
    return [(socket.AF_INET6 if ":" in ip else socket.AF_INET,
             socket.SOCK_STREAM, 0, "", (ip, 443)) for ip in addresses]


@pytest.mark.parametrize("addresses", [
    ("127.0.0.1",), ("169.254.1.1",), ("::1",), ("::ffff:10.1.2.3",),
    ("8.8.8.8", "192.168.1.1"), ("224.0.0.1",), ("fec0::1",),
])
def test_policy_rejects_non_public_answers(monkeypatch, addresses):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: dns_answers(*addresses))
    with pytest.raises(safe_http.UnsafeProxyUrl):
        safe_http.public_addresses("maps.example.org", 443)


@pytest.mark.parametrize("method", ["HEAD", "GET"])
def test_https_redirect_uses_validated_addresses_and_original_tls_names(method):
    urls = ["https://maps.example.org/layers", "https://data.example.org:8443/file"]
    raw_redirect = urllib3.response.HTTPResponse(
        status=302, headers={"Location": urls[1]}, body=BytesIO(), preload_content=False)
    raw_ok = urllib3.response.HTTPResponse(
        status=200, body=BytesIO(b"map"), preload_content=False)
    with patch.object(socket, "getaddrinfo", side_effect=[
        dns_answers("8.8.8.8"), dns_answers("2001:4860:4860::8888")
    ]) as dns, patch.object(urllib3, "HTTPSConnectionPool") as pools:
        pool = pools.return_value
        pool.urlopen.side_effect = [raw_redirect, raw_ok]
        with safe_http.direct_request(method, urls[0], timeout=5, headers={},
                                      allowed_host_ports={("data.example.org", 8443)}) as r:
            assert r.status_code == 200
        assert dns.call_count == 2
        for call, address, host in zip(pools.call_args_list,
                ["8.8.8.8", "2001:4860:4860::8888"],
                ["maps.example.org", "data.example.org"]):
            assert call.args[0] == address
            assert call.kwargs["server_hostname"] == call.kwargs["assert_hostname"] == host
            assert call.kwargs["cert_reqs"] == ssl.CERT_REQUIRED
        assert [c.args[0] for c in pool.urlopen.call_args_list] == [method, method]
        assert [c.kwargs["headers"]["Host"] for c in pool.urlopen.call_args_list] == [
            "maps.example.org", "data.example.org:8443"]
        assert pool.close.call_count == 2


def test_rejected_redirect_closes_response_before_connecting_again():
    raw = urllib3.response.HTTPResponse(status=302, headers={"Location": "/other"},
                                        body=BytesIO(), preload_content=False)
    with patch.object(socket, "getaddrinfo", side_effect=[
        dns_answers("8.8.8.8"), dns_answers("::1")
    ]), patch.object(urllib3, "HTTPSConnectionPool") as pools:
        pools.return_value.urlopen.return_value = raw
        with pytest.raises(safe_http.UnsafeProxyUrl):
            with safe_http.direct_request("GET", "https://maps.example.org/file", timeout=5, headers={}):
                pytest.fail("blocked redirect returned a response")
        assert pools.call_count == 1
        pools.return_value.close.assert_called_once()


def test_dns_failure_is_connection_error():
    with patch.object(socket, "getaddrinfo", side_effect=socket.gaierror):
        with pytest.raises(requests.ConnectionError):
            safe_http.public_addresses("maps.example.org", 443)


@pytest.mark.parametrize(("upstream_error", "expected"), [
    (urllib3.exceptions.ConnectTimeoutError(), requests.Timeout),
    (urllib3.exceptions.NewConnectionError(None, "refused"), requests.ConnectionError),
])
def test_failed_connection_closes_pool(upstream_error, expected):
    with patch.object(socket, "getaddrinfo", return_value=dns_answers("8.8.8.8")), patch.object(
        urllib3, "HTTPConnectionPool"
    ) as pools:
        pools.return_value.urlopen.side_effect = upstream_error
        with pytest.raises(expected):
            with safe_http.direct_request("HEAD", "http://maps.example.org/map",
                                          timeout=5, headers={}):
                pytest.fail("unavailable origin returned a response")
        pools.return_value.close.assert_called_once()


def test_port_rejected_before_dns_and_exception_still_requires_public_addresses():
    url = "https://maps.example.org:8443/preview"
    with patch.object(socket, "getaddrinfo", return_value=dns_answers("127.0.0.1")) as dns:
        with pytest.raises(safe_http.preview.PreviewError) as denied:
            with safe_http.direct_request("GET", url, timeout=5, headers={}):
                pytest.fail("unexpected response")
        assert denied.value.status == 409
        dns.assert_not_called()
        with pytest.raises(safe_http.UnsafeProxyUrl):
            with safe_http.direct_request("GET", url, timeout=5, headers={},
                                          allowed_host_ports={("maps.example.org", 8443)}):
                pytest.fail("unexpected response")
        dns.assert_called_once()


def test_head_fallback_and_redirect_share_remaining_time(monkeypatch):
    now = [0]
    monkeypatch.setattr(safe_http.preview.time, "monotonic", lambda: now[0])
    timeouts = []

    def reply(method, path, **kwargs):
        timeouts.append(kwargs["timeout"])
        now[0] += 3
        status, headers = 200, {}
        if method == "HEAD":
            status = 405
        elif path == "/start":
            status, headers = 302, {"Location": "/finish"}
        return urllib3.response.HTTPResponse(
            status=status, headers=headers, body=BytesIO(b"ok"), preload_content=False)

    with patch.object(socket, "getaddrinfo", return_value=dns_answers("8.8.8.8")), patch.object(
            urllib3, "HTTPSConnectionPool") as pools:
        pools.return_value.urlopen.side_effect = reply
        _, _, body = safe_http.fetch_preview(
            safe_http.preview.Deadline(10), lambda host, port: None,
            url="https://maps.example.org/start", timeout=20, headers={},
            blocked_networks=(), allowed_host_ports=(), proxy=None,
            max_file_size=1024, chunk_size=128)
    assert timeouts == [10, 7, 4]
    assert body == b"ok"
