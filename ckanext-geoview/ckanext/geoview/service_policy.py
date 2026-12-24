"""Response formats consumed by the OpenLayers service viewer."""
from io import BytesIO
from urllib.parse import parse_qsl, urlsplit

from lxml import etree

from ckanext.resourceproxy.response_policy import Content, Inspection, read_json

SERVICE_MODE = "ckanext.geoview.service_proxy.response_mode"
WMS = "http://www.opengis.net/wms"
WFS = "http://www.opengis.net/wfs"
WFS2 = WFS + "/2.0"
WMTS = "http://www.opengis.net/wmts/1.0"
XSD = "http://www.w3.org/2001/XMLSchema"
GML = "http://www.opengis.net/gml"
OPERATIONS = {
    ("wms", "getcapabilities"): ("wms_capabilities",),
    ("wms", "getmap"): ("png", "jpeg"),
    ("wfs", "getcapabilities"): ("wfs_capabilities",),
    ("wfs", "describefeaturetype"): ("xsd",),
    ("wfs", "getfeature"): ("gml",),
    ("wmts", "getcapabilities"): ("wmts_capabilities",),
    ("wmts", "gettile"): ("png", "jpeg"),
    ("arcgis", "descriptor"): ("arcgis_descriptor",),
    ("arcgis", "query"): ("arcgis_features",),
}
FORMATS = {"image/png": "png", "image/jpeg": "jpeg"}
MAX_PIXELS = 4096 * 4096


def _xml_root(data):
    parser = etree.XMLParser(resolve_entities=False, no_network=True,
                             load_dtd=False, recover=False, huge_tree=False)
    root = etree.fromstring(bytes(data), parser)
    tree = root.getroottree()
    if tree.docinfo.doctype or tree.xpath("//processing-instruction()"):
        raise ValueError("Unsupported XML directives")
    if tree.docinfo.encoding.upper() not in ("UTF-8", "UTF8", "US-ASCII"):
        raise ValueError("Unsupported XML encoding")
    return root


def _operation(resource_format, method, url, headers, body):
    params = parse_qsl(urlsplit(url).query, keep_blank_values=True, max_num_fields=256)
    if method == "POST":
        if not body or len(body) > 1024 * 1024:
            raise ValueError("Invalid request size")
        if headers.get("Content-Type", "").split(";")[0] == "application/x-www-form-urlencoded":
            params.extend(parse_qsl(body.decode(), keep_blank_values=True, max_num_fields=256))
        else:
            root = _xml_root(body)
            params.extend([("service", root.get("service", resource_format)),
                           ("request", etree.QName(root).localname)])
    values = {}
    for key, value in params:
        key, value = key.lower(), value.strip().lower()
        if key in ("service", "request", "f", "format", "outputformat", "version"):
            if not value or values.setdefault(key, value) != value:
                raise ValueError("Ambiguous operation")
    service = values.get("service", resource_format)
    request = values.get("request", "")
    if resource_format in ("esri rest", "arcgis_rest"):
        if "service" in values or request or values.get("f") not in ("json", "pjson"):
            raise ValueError("Unknown ArcGIS request")
        service = "arcgis"
        request = "query" if urlsplit(url).path.rstrip("/").lower().endswith("/query") else "descriptor"
    elif service != resource_format:
        raise ValueError("Service does not match resource")
    expected = OPERATIONS.get((service, request))
    if not expected:
        raise ValueError("Unknown operation")
    if request in ("getmap", "gettile") and "format" in values:
        expected = (FORMATS[values["format"]],)
    if request == "getfeature" and values.get("outputformat", "gml2") not in (
            "gml2", "gml3", "gml32", "application/gml+xml"):
        raise ValueError("Unsupported feature format")
    return service + "." + request, expected


def service_inspection(resource_format, method, url, headers, body):
    try:
        operation, expected = _operation(
            resource_format.strip().lower(), method, url, headers, body)
    except (ValueError, KeyError, etree.XMLSyntaxError):
        operation, expected = "unknown", ()
    return Inspection("service", operation, expected, inspect_service,
                      stage=method, resource_format=resource_format)


def _xml_kind(root):
    name = etree.QName(root)
    ns, tag = name.namespace, name.localname
    if tag in ("ServiceExceptionReport", "ExceptionReport", "ServiceException"):
        return "service_exception"
    if tag.lower() in ("html", "svg"):
        return "active_document"
    for node in root.iter(etree.Element):
        qname = etree.QName(node)
        if qname.namespace in ("http://www.w3.org/1999/xhtml", "http://www.w3.org/2000/svg",
                               "http://www.w3.org/2001/XInclude", "http://www.w3.org/1999/XSL/Transform"):
            return "active_document"
        if qname.localname.lower() in ("script", "html", "svg", "iframe", "object", "embed"):
            return "active_document"
    version = root.get("version")
    if tag == "WMS_Capabilities" and ns == WMS and version == "1.3.0":
        if root.find(f"{{{WMS}}}Capability/{{{WMS}}}Layer") is not None:
            return "wms_capabilities"
    if tag == "WMT_MS_Capabilities" and ns is None and version in ("1.1.0", "1.1.1"):
        if root.find("Capability/Layer") is not None:
            return "wms_capabilities"
    if tag == "WFS_Capabilities" and ns in (WFS, WFS2):
        if root.find(f"{{{ns}}}FeatureTypeList") is not None:
            return "wfs_capabilities"
    if tag == "schema" and ns == XSD and root.find(f"{{{XSD}}}element") is not None:
        return "xsd"
    if tag == "FeatureCollection" and ns in (WFS, WFS2, GML, GML + "/3.2"):
        return "gml"
    if tag == "Capabilities" and ns == WMTS and root.find(f"{{{WMTS}}}Contents") is not None:
        return "wmts_capabilities"
    return "unexpected_xml"


def _inspect_xml(body):
    try:
        kind = _xml_kind(_xml_root(body))
    except (etree.XMLSyntaxError, ValueError):
        return Content("invalid_xml")
    if kind in ("wms_capabilities", "wfs_capabilities", "wmts_capabilities", "xsd", "gml"):
        aliases = ("text/xml",)
        if kind == "wms_capabilities":
            aliases += ("application/vnd.ogc.wms_xml",)
        elif kind == "gml":
            aliases += ("application/gml+xml",)
        return Content(kind, "application/xml", aliases)
    return Content(kind)


def _inspect_image(body):
    from PIL import Image
    try:
        with Image.open(BytesIO(body), formats=("PNG", "JPEG")) as image:
            if image.width * image.height > MAX_PIXELS or getattr(image, "is_animated", False):
                return Content("image_limit")
            image.verify()
        with Image.open(BytesIO(body), formats=("PNG", "JPEG")) as image:
            image.load()
            return Content(image.format.lower(), Image.MIME[image.format])
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return Content("invalid_image")


def _inspect_arcgis(body):
    try:
        data = read_json(body)
    except (ValueError, RecursionError):
        return Content("invalid_json")
    if not isinstance(data, dict) or "error" in data:
        return Content("service_exception")
    if isinstance(data.get("features"), list) and "geometryType" in data:
        return Content("arcgis_features", "application/json")
    if isinstance(data.get("layers"), list) or (
            isinstance(data.get("fields"), list) and "geometryType" in data):
        return Content("arcgis_descriptor", "application/json")
    return Content("unexpected_json")


def inspect_service(body):
    if body.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
        return _inspect_image(body)
    prefix = body[:256].removeprefix(b"\xef\xbb\xbf").lstrip().lower()
    if prefix.startswith((b"<html", b"<!doctype html")):
        return Content("html")
    if prefix.startswith(b"<"):
        return _inspect_xml(body)
    if prefix.startswith(b"{"):
        return _inspect_arcgis(body)
    return Content("unknown")
