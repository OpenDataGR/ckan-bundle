from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
from threading import Thread

from flask_babel import Babel
from flask import Flask
import pytest

from ckanext.resourceproxy import blueprint
from ckanext.resourceproxy.response_policy import RESOURCE_MODE, inspect_geojson


COLLECTION = b'{"type":"FeatureCollection","features":[]}'
MIME = "application/json;charset=UTF-8"


@pytest.fixture
def resource(monkeypatch):
    """Use the real HEAD/GET path, supervisor and policy against a fixture proxy."""
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            calls.append("HEAD")
            self.send_response(self.server.head_status)
            self.end_headers()

        def do_GET(self):
            calls.append("GET")
            self.send_response(self.server.status)
            self.send_header("Content-Type", self.server.mime)
            self.end_headers()
            self.wfile.write(self.server.body)

        def log_message(self, *args):
            pass

    app = Flask(__name__)
    Babel(app)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.calls = calls
        server.head_status = 405
        server.status = 200
        server.mime = MIME
        server.body = COLLECTION
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        monkeypatch.setattr(blueprint, "config", {
            "ckan.resource_proxy.timeout": 3,
            "ckan.resource_proxy.max_file_size": 65536,
            "ckan.resource_proxy.chunk_size": 4096,
            "ckan.download_proxy": f"http://127.0.0.1:{server.server_port}",
        })
        data = {"url": "http://maps.example.test/resource?token=omit-this", "format": "GeoJSON"}
        monkeypatch.setattr(blueprint, "get_action", lambda name: lambda *args: data)
        try:
            with app.test_request_context():
                yield server
        finally:
            server.shutdown()
            thread.join()


def preview(mode):
    blueprint.config[RESOURCE_MODE] = mode
    return blueprint.proxy_resource({}, {"resource_id": "test-id"})


def test_modes_and_rollback_preserve_fetch_count(resource, caplog):
    caplog.set_level(logging.INFO, logger="ckanext.resourceproxy.response_policy")
    result = preview("strict")
    assert result.status_code == 200 and result.data == COLLECTION
    assert result.content_type == "application/geo+json"
    assert result.headers["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in result.headers["Content-Security-Policy"]
    assert "host=maps.example.test" in caplog.text
    assert "stage=GET" in caplog.text
    assert "basic=allow strict=allow" in caplog.text

    resource.mime = "text/plain"
    assert preview("basic").content_type == "application/geo+json"
    assert preview("strict").status_code == 502
    assert "strict=mime_mismatch" in caplog.text
    resource.body = b"<html>not a preview</html>"
    resource.mime = MIME
    blocked = preview("basic")
    assert blocked.status_code == 502 and blocked.mimetype == "text/plain"
    assert resource.body not in blocked.data
    audit = preview("audit")
    assert audit.status_code == 200 and audit.data == resource.body
    assert audit.content_type == MIME
    assert "Content-Security-Policy" not in audit.headers
    assert "basic=html strict=html" in caplog.text
    assert "omit-this" not in caplog.text and "not a preview" not in caplog.text
    assert resource.calls == ["HEAD", "GET"] * 5


def test_http_errors_preserve_stage(resource, caplog):
    resource.head_status = 502
    assert preview("strict").status_code == 502
    assert resource.calls == ["HEAD"]
    assert "stage=HEAD" in caplog.text and "upstream=502" in caplog.text
    resource.head_status = 405
    resource.status = 404
    assert preview("basic").status_code == 502
    assert "stage=GET" in caplog.text and "upstream=404" in caplog.text


def failing_parser(body):
    raise RuntimeError("private diagnostic")


def interrupted_parser(body):
    raise SystemExit(1)


@pytest.mark.parametrize("parser", [failing_parser, interrupted_parser])
def test_audit_survives_parser_error(resource, monkeypatch, caplog, parser):
    monkeypatch.setattr(blueprint, "inspect_geojson", parser)
    result = preview("audit")
    assert result.data == COLLECTION and result.content_type == MIME
    assert preview("basic").status_code == 502
    assert "inspection_failed" in caplog.text
    assert "private diagnostic" not in caplog.text


@pytest.mark.parametrize("data", [
    b'{"type":"Point","coordinates":[0,1]}',
    b'{"type":"GeometryCollection","geometries":[]}',
    b'{"type":"Feature","properties":null,"geometry":null}',
    b'\xef\xbb\xbf' + COLLECTION,
])
def test_geojson_documents(data):
    assert inspect_geojson(data).kind == "geojson"


@pytest.mark.parametrize("data", [
    b'{}', b'[]', b'{"type":"FeatureCollection","features":[{}]}',
    b'{"type":"Point","coordinates":[0,"1"]}',
    b'{"type":"Point","coordinates":[0,NaN]}',
    b'{"type":"Point","coordinates":[0,1e999]}',
    b'{"type":"Point","type":"Point","coordinates":[0,1]}',
    COLLECTION + b"bad",
])
def test_malformed_or_unexpected_documents(data):
    assert not inspect_geojson(data).mime
