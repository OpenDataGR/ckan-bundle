"""Run geoview's HTTP parser and deadline against an ordinary fixture server."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import threading
import time
from unittest.mock import patch

import pytest

from ckanext.geoview import preview, safe_http
from ckanext.geoview.service_policy import service_inspection


def fixture_fetch(deadline, report, *, port, **kwargs):
    def open_fixture(connection):
        sock = socket.socket()
        sock.connect(("127.0.0.1", port))
        return sock

    answers = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 80))]
    with patch.object(socket, "getaddrinfo", return_value=answers), patch.object(
        safe_http._PinnedConnectionMixin, "_new_conn", open_fixture
    ):
        return safe_http.fetch_preview(deadline, report, **kwargs)


@pytest.fixture
def ogc_server():
    closed = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/valid"):
                self.send_response(200)
                self.send_header("Content-Type", "text/xml;charset=UTF-8")
                self.end_headers()
                self.wfile.write(
                    b'<WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms">'
                    b'<Capability><Layer/></Capability></WMS_Capabilities>')
                return
            if self.path.startswith("/capabilities"):
                self.send_response(502)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html>provider error</html>")
                return
            if self.path == "/map":
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.end_headers()
                self.wfile.write(b"tile")
                return

            self.wfile.write(b"HTTP/1.1 200 OK\r\n")
            fragment = b"X-Progress: 1\r\n"
            if self.path == "/body":
                self.wfile.write(b"Content-Type: image/png\r\n\r\n" + b"x" * 8192)
                fragment = b"x"
            try:
                while True:
                    self.wfile.write(fragment)
                    time.sleep(0.06)
            except OSError:
                closed.set()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_port, closed
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("phase", ["headers", "body"])
def test_wall_deadline_closes_connection_and_next_map_has_own_budget(ogc_server, phase):
    port, closed = ogc_server
    opts = dict(port=port, url="http://maps.example.test/" + phase, method="GET",
                headers={}, body=None, timeout=(5, 5), max_redirects=5,
                allowed_host_ports=set(), max_file_size=65536)
    start = time.monotonic()
    with pytest.raises(preview.PreviewError) as caught:
        preview.run_preview(fixture_fetch, opts, 1.5)
    assert caught.value.status == 504
    assert (caught.value.host, caught.value.port) == ("maps.example.test", 80)
    assert 1.3 <= time.monotonic() - start < 3.5
    assert closed.wait(1)

    opts["url"] = "http://maps.example.test/map"
    content_type, _, data = preview.run_preview(fixture_fetch, opts, 5)
    assert (content_type, data) == ("image/png", b"tile")


def test_supervisor_reports_real_upstream_status(ogc_server):
    port, _ = ogc_server
    url = "http://maps.example.test/capabilities?REQUEST=GetCapabilities"
    inspection = service_inspection("WMS", "GET", url, {}, None)
    opts = dict(port=port, url=url, method="GET", headers={}, body=None,
                timeout=(5, 5), max_redirects=5, allowed_host_ports=set(),
                max_file_size=65536, inspection=inspection)
    mime, _, body = preview.run_preview(fixture_fetch, opts, 5)
    assert mime == "text/html" and body == b"<html>provider error</html>"
    assert (inspection.host, inspection.status) == ("maps.example.test", 502)
    assert inspection.content.kind == "html"
    assert inspection.decisions(mime) == ("upstream_status", "upstream_status")

    opts["url"] = url.replace("/capabilities", "/valid")
    opts["inspection"] = service_inspection("WMS", "GET", opts["url"], {}, None)
    mime, _, body = preview.run_preview(fixture_fetch, opts, 5)
    assert mime == "text/xml;charset=UTF-8"
    assert body.startswith(b"<WMS_Capabilities")
    assert opts["inspection"].decisions("text/xml") == ("allow", "allow")
