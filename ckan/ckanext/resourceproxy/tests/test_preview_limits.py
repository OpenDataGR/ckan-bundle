"""Integration with an ordinary local forward proxy and a synthetic resolver."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import multiprocessing
import threading
import time
from unittest.mock import patch

import pytest

from ckanext.resourceproxy import preview, safe_http


def options(proxy=None):
    return dict(url="http://maps.example.test/preview", timeout=5, headers={},
                blocked_networks=[], allowed_host_ports=set(), proxy=proxy,
                max_file_size=65536, chunk_size=4096)


def delayed_dns(deadline, target, **kwargs):
    with patch.object(safe_http.socket, "getaddrinfo", side_effect=lambda *a, **k: time.sleep(20)):
        return safe_http.fetch_preview(deadline, target, **kwargs)


def test_dns_worker_stops_at_deadline():
    initial_workers = multiprocessing.active_children()
    start = time.monotonic()
    with pytest.raises(preview.PreviewError) as caught:
        preview.run_preview(delayed_dns, options(), 1.5)
    assert caught.value.status == 504
    assert (caught.value.host, caught.value.port) == ("maps.example.test", 80)
    assert 1.3 <= time.monotonic() - start < 3.5
    assert multiprocessing.active_children() == initial_workers


@pytest.fixture
def forward_proxy():
    methods = []
    closed = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            methods.append("HEAD")
            self.send_response(405)
            self.end_headers()

        def do_GET(self):
            methods.append("GET")
            if self.server.mode == "redirect":
                self.send_response(302)
                self.send_header("Location", "https://other.example.test:8443/data")
            else:
                self.send_response(200)
                self.send_header("Content-Type", "application/geo+json")
            self.end_headers()
            if self.server.mode == "body":
                try:
                    while True:
                        self.wfile.write(b"x")
                        time.sleep(0.03)
                except OSError:
                    closed.set()
            elif self.server.mode == "ok":
                self.wfile.write(b'{"features":[]}')

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server, options("http://127.0.0.1:%s" % server.server_port), methods, closed
        finally:
            server.shutdown()
            thread.join()


def test_forward_proxy_shares_one_budget_and_checks_redirects(forward_proxy):
    server, opts, methods, closed = forward_proxy
    server.mode = "redirect"
    with pytest.raises(preview.PreviewError) as blocked:
        preview.run_preview(safe_http.fetch_preview, opts, 5)
    assert (blocked.value.status, blocked.value.host, blocked.value.port) == (
        409, "other.example.test", 8443)
    assert methods == ["HEAD", "GET"]

    server.mode = "body"
    with pytest.raises(preview.PreviewError) as expired:
        preview.run_preview(safe_http.fetch_preview, opts, 1)
    assert expired.value.status == 504
    assert closed.wait(1)

    server.mode = "ok"
    content_type, _, data = preview.run_preview(safe_http.fetch_preview, opts, 5)
    assert (content_type, data) == ("application/geo+json", b'{"features":[]}')


def test_route_returns_504_without_partial_content(forward_proxy, monkeypatch):
    from flask import Flask, abort
    from ckanext.resourceproxy import blueprint

    server, opts, _, closed = forward_proxy
    server.mode = "body"
    app = Flask(__name__)
    monkeypatch.setattr(blueprint, "config", {
        "ckan.resource_proxy.total_timeout": 1, "ckan.resource_proxy.timeout": 5,
        "ckan.resource_proxy.max_file_size": 65536, "ckan.resource_proxy.chunk_size": 4096,
        "ckan.download_proxy": opts["proxy"],
    })
    monkeypatch.setattr(blueprint, "get_action", lambda name: lambda *args: {"url": opts["url"]})
    monkeypatch.setattr(blueprint, "abort", lambda status, detail: abort(status, description=detail))
    app.add_url_rule("/preview", view_func=lambda: blueprint.proxy_resource({}, {"resource_id": "test"}))
    result = app.test_client().get("/preview")
    assert result.status_code == 504
    assert b"Upstream request timed out" in result.data
    assert closed.wait(1)


def test_port_exceptions_are_normalized_exact_pairs():
    pairs = preview.allowed_ports("BÜCHER.example.:8443 [2001:4860:0:0::8888]:8080")
    preview.check_port("xn--bcher-kva.example", 8443, pairs)
    preview.check_port("2001:4860::8888", 8080, pairs)
    for host, port in [("other.example", 8443), ("bücher.example", 8080)]:
        with pytest.raises(preview.PreviewError):
            preview.check_port(host, port, pairs)
    for entry in ("*:8443", "x.example:0", "[::1]extra:443", "x.example:65536",
                  "user@x.example:8443", "https://x.example:8443", "x.example:443/path"):
        with pytest.raises(ValueError):
            preview.allowed_ports(entry)
