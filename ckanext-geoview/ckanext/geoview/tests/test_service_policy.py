from io import BytesIO

from flask_babel import Babel
from flask import Flask, request
from PIL import Image
import pytest

from ckanext.geoview import preview, utils
from ckanext.geoview.service_policy import SERVICE_MODE, inspect_service, service_inspection

CAPABILITIES = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms">'
    b'<Capability><Layer/></Capability></WMS_Capabilities>'
)
EXCEPTION = b'<ServiceExceptionReport><ServiceException>no layer</ServiceException></ServiceExceptionReport>'


def test_resource_proxy_and_basemap(monkeypatch, caplog):
    """Same transport, policy on resource requests only."""
    received = []
    app = Flask(__name__)
    Babel(app)
    endpoint = "https://maps.example.test/map?token=omit-this"
    payload = b"<html>provider error</html>"

    def run(fetch, options, seconds):
        received.append(options["url"])
        if "inspection" in options:
            inspection = options["inspection"]
            inspection.host = "maps.example.test"
            inspection.upstream("GET", 502)
            inspection.content = inspection.classify(payload)
        return "text/html;charset=UTF-8", "UTF-8", payload

    monkeypatch.setattr(preview, "run_preview", run)
    monkeypatch.setattr(utils.toolkit, "get_action", lambda name: lambda *args: {
        "url": endpoint, "format": "WMS",
    })
    with app.test_request_context("/?SERVICE=WMS&REQUEST=GetCapabilities"):
        for mode in ("audit", "basic", "strict", "audit"):
            monkeypatch.setitem(utils.toolkit.config, SERVICE_MODE, mode)
            response = utils.proxy_service_resource(request, {}, {"resource_id": "wmstest"})
            if mode == "audit":
                assert response.data == payload and response.status_code == 200
                assert response.content_type == "text/html;charset=UTF-8"
                assert "X-Content-Type-Options" not in response.headers
            else:
                assert response.status_code == 502 and response.mimetype == "text/plain"
                assert b"provider error" not in response.data
                assert response.headers["X-Content-Type-Options"] == "nosniff"
                assert "sandbox" in response.headers["Content-Security-Policy"]
        assert "operation=wms.getcapabilities" in caplog.text
        assert "upstream=502 status=200" in caplog.text
        assert "upstream=502 status=502" in caplog.text
        assert "omit-this" not in caplog.text and "provider error" not in caplog.text
        caplog.clear()
        monkeypatch.setitem(utils.toolkit.config, SERVICE_MODE, "strict")
        assert utils.proxy_service_url(request, endpoint, "basemap").data == payload
        assert "preview_policy" not in caplog.text
    assert len(received) == 5


def test_wms_error_document_even_with_200():
    check = service_inspection("WMS", "GET", "https://maps.test/?REQUEST=GetMap", {}, None)
    check.upstream("GET", 200)
    check.content = inspect_service(EXCEPTION)
    assert check.decisions("text/xml") == ("service_exception", "service_exception")
    check.content = inspect_service(CAPABILITIES)
    assert check.decisions("text/xml") == ("allow", "unexpected_content")


@pytest.mark.parametrize("fmt,mime", [("PNG", "image/png"), ("JPEG", "image/jpeg")])
def test_map_images(fmt, mime):
    buf = BytesIO()
    Image.new("RGB", (256, 256)).save(buf, fmt)
    result = inspect_service(buf.getvalue())
    assert result.mime == mime
    assert not inspect_service(buf.getvalue()[:24]).mime


@pytest.mark.parametrize("service,operation,body,mime", [
    ("WMS", "GetCapabilities", CAPABILITIES, "text/xml"),
    ("WMS", "GetCapabilities", b'<WMT_MS_Capabilities version="1.1.1"><Capability><Layer/></Capability></WMT_MS_Capabilities>', "application/vnd.ogc.wms_xml"),
    ("WFS", "GetCapabilities", b'<WFS_Capabilities xmlns="http://www.opengis.net/wfs"><FeatureTypeList/></WFS_Capabilities>', "application/xml"),
    ("WFS", "DescribeFeatureType", b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="roads"/></xs:schema>', "text/xml"),
    ("WFS", "GetFeature&outputFormat=GML2", b'<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0"/>', "application/gml+xml"),
    ("WMTS", "GetCapabilities", b'<Capabilities xmlns="http://www.opengis.net/wmts/1.0"><Contents/></Capabilities>', "text/xml"),
])
def test_xml_service_operations(service, operation, body, mime):
    url = f"https://maps.test/?SeRvIcE={service}&request={operation}"
    check = service_inspection(service, "GET", url, {}, None)
    check.upstream("GET", 200)
    check.content = inspect_service(body)
    assert check.decisions(mime) == ("allow", "allow")
    assert check.decisions("text/plain") == ("allow", "mime_mismatch")
    assert check.content.mime == "application/xml"


@pytest.mark.parametrize("body", [
    b"<html>error</html>", b"<svg/>", b"<unknown/>", CAPABILITIES[:-10],
    b'<!DOCTYPE WMS_Capabilities>' + CAPABILITIES.split(b"?>")[1],
    b'<?xml-stylesheet type="text/xsl"?>' + CAPABILITIES.split(b"?>")[1],
    CAPABILITIES.replace(b"<Layer/>", b"<Layer><html/></Layer>"),
    CAPABILITIES.replace(b"/wms", b"/other"), b'{"error":{"code":404}}',
])
def test_service_rejects_non_preview_content(body):
    assert not inspect_service(body).mime


@pytest.mark.parametrize("query", [
    "request=GetMap&Request=GetCapabilities", "service=WFS&request=GetCapabilities",
    "request=GetMap&format=unsupported", "request=unknown", "",
])
def test_unknown_or_ambiguous_request(query):
    check = service_inspection("wms", "GET", "https://maps.test/?" + query, {}, None)
    check.upstream("GET", 200)
    check.content = inspect_service(CAPABILITIES)
    assert check.decisions("text/xml") == ("allow", "unknown_operation")


def test_post_and_arcgis_descriptor():
    check = service_inspection("wfs", "POST", "https://maps.test/",
                               {"Content-Type": "application/xml"}, b'<GetFeature service="WFS"/>')
    assert check.expected == ("gml",)
    check = service_inspection("esri rest", "GET", "https://maps.test/36?f=pjson", {}, None)
    check.upstream("GET", 200)
    check.content = inspect_service(b'{"geometryType":"esriGeometryPoint","fields":[]}')
    assert check.decisions("application/json") == ("allow", "allow")
