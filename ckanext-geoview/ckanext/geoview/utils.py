# -*- coding: utf-8 -*-

import json
import logging
from six.moves.urllib.parse import parse_qsl, urlencode, urlsplit


from ckan import plugins as p
from ckan.plugins import toolkit
from ckanext.geoview import preview, safe_http
from ckanext.geoview.service_policy import SERVICE_MODE, service_inspection

log = logging.getLogger(__name__)

GEOJSON_MAX_FILE_SIZE = 25 * 1024 * 1024
GEOJSON_MAX_FEATURES = 500
GEOJSON_MAX_COORDINATES = 400000


SERVICE_PROXY_MAX_FILE_SIZE_MB = 3
SERVICE_PROXY_CONNECT_TIMEOUT = 10
SERVICE_PROXY_READ_TIMEOUT = 90
SERVICE_PROXY_TOTAL_TIMEOUT = 100
SERVICE_PROXY_TIMEOUT_OVERRIDE = "ckanext.geoview.service_proxy.total_timeout_override"
SERVICE_PROXY_TIMEOUT_CHOICES = ("15", "25", "30", "45", "60", "100")
SERVICE_PROXY_MAX_REDIRECTS = 10
SERVICE_PROXY_MAX_CONNECT_TIMEOUT = 60
SERVICE_PROXY_MAX_READ_TIMEOUT = 300
SERVICE_PROXY_MAX_REDIRECT_LIMIT = 20

# HTTP request parameters that may conflict with OGC services
# protocols and should be excluded from proxied calls
OGC_EXCLUDED_PARAMS = [
    "service",
    "version",
    "request",
    "outputformat",
    "typename",
    "layers",
    "srsname",
    "bbox",
    "maxfeatures",
]


def _plain_text_response(status_code, body):
    if toolkit.check_ckan_version("2.9"):
        from flask import make_response

        response = make_response(body, status_code)
    else:
        response = toolkit.response
        response.status_int = status_code
        response.body = body

    response.content_type = "text/plain"
    response.charset = "utf-8"
    return response


def _as_config_list(value):
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        return value
    return [item for item in value.replace(",", " ").split() if item]


def _force_http_for_configured_hosts(parts):
    hosts = [
        host.lower()
        for host in _as_config_list(
            toolkit.config.get("ckanext.geoview.force_http_hosts")
        )
    ]
    hostname = (parts.hostname or "").lower()
    if hostname in hosts and parts.scheme == "https":
        log.info("Forcing HTTP for proxied geoview service host %s", hostname)
        return parts._replace(scheme="http")
    return parts


def proxy_service_resource(request, context, data_dict):
    """ Chunked proxy for resources. To make sure that the file is not too
    large, first, we try to get the content length from the headers.
    If the headers to not contain a content length (if it is a chinked
    response), we only transfer as long as the transferred data is less
    than the maximum file size. """
    resource_id = data_dict["resource_id"]
    log.info("Proxify resource {id}".format(id=resource_id))
    resource = toolkit.get_action("resource_show")(context, {"id": resource_id})
    url = resource["url"]
    return proxy_service_url(request, url, resource_id, resource_format=resource.get("format") or "")


def _prepare_service_proxy_request(req, url):
    method = req.environ["REQUEST_METHOD"]
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        port = parts.port
    except (TypeError, ValueError) as exc:
        raise safe_http.UnsafeProxyUrl("URL is malformed.") from exc
    if not parts.scheme or not parts.netloc:
        raise safe_http.UnsafeProxyUrl("URL is missing a scheme or host.")
    if not hostname:
        raise safe_http.UnsafeProxyUrl("URL hostname is missing.")
    if port is not None and not 1 <= port <= 65535:
        raise safe_http.UnsafeProxyUrl("URL port is invalid.")
    parts = _force_http_for_configured_hosts(parts)
    params = parse_qsl(parts.query, keep_blank_values=True)

    if not p.toolkit.asbool(
        toolkit.config.get(
            "ckanext.geoview.forward_ogc_request_params", "False"
        )
    ):
        # Remove conflicting parameters from the stored resource URL.  The
        # viewer's current OGC parameters are appended below unchanged.
        params = [
            (key, value)
            for key, value in params
            if key.lower() not in OGC_EXCLUDED_PARAMS
        ]
        parts = parts._replace(query=urlencode(params))

    parts = parts._replace(fragment="")
    url = parts.geturl()

    headers = {}
    body = None
    if method == "POST":
        content_type = req.environ.get("CONTENT_TYPE")
        if content_type:
            headers["Content-Type"] = content_type
        body = req.get_data() if hasattr(req, "get_data") else req.body
    else:
        method = "GET"
        query_string = req.query_string
        if isinstance(query_string, bytes):
            query_string = query_string.decode("latin-1")
        if query_string:
            separator = "&" if urlsplit(url).query else "?"
            url = "{0}{1}{2}".format(url, separator, query_string)

    return method, url, headers, body


def proxy_service_url(req, url, source_id=None, *, resource_format=None):
    try:
        method, url, headers, body = _prepare_service_proxy_request(req, url)
    except safe_http.UnsafeProxyUrl:
        return toolkit.abort(409, detail="Invalid upstream URL.")

    # Basemap URLs share the transport, but have no resource policy.
    inspection = None
    if resource_format is not None:
        mode = toolkit.config.get(SERVICE_MODE, "audit")
        inspection = service_inspection(resource_format, method, url, headers, body)

    prefix = "ckanext.geoview.service_proxy."
    try:
        exceptions = preview.allowed_ports(toolkit.config.get(prefix + "allowed_host_ports"))
        options = dict(
            method=method, url=url, headers=headers, body=body,
            timeout=(get_service_proxy_connect_timeout(), get_service_proxy_read_timeout()),
            max_redirects=get_service_proxy_max_redirects(),
            max_file_size=get_service_proxy_max_file_size(), allowed_host_ports=exceptions,
        )
        if inspection:
            options["inspection"] = inspection
        content_type, encoding, data = preview.run_preview(
            safe_http.fetch_preview, options, get_service_proxy_total_timeout())
    except (ValueError, TypeError):
        log.error("Invalid geoview service proxy configuration")
        return toolkit.abort(503, detail="Invalid geoview service proxy configuration.")
    except preview.PreviewError as exc:
        log.warning("Geoview proxy source=%s host=%s port=%s elapsed=%.3fs status=%s reason=%s",
                    source_id, exc.host, exc.port, exc.elapsed, exc.status, exc.reason)
        if inspection:
            error = inspection.transport_error(source_id, mode, exc)
            if error is not None:
                return error
        if exc.plain:
            return _plain_text_response(exc.status, str(exc))
        return toolkit.abort(exc.status, detail=str(exc))

    if toolkit.check_ckan_version("2.9"):
        from flask import make_response
        response = make_response(data)
    else:
        response = toolkit.response
        response.body_file.write(data)
    if encoding and (not inspection or mode == "audit"):
        response.charset = encoding
    if inspection:
        return inspection.respond(source_id, mode, response, content_type)
    response.content_type = content_type
    return response


def get_common_map_config():
    """Returns a dict with all configuration options related to the common
    base map (ie those starting with 'ckanext.spatial.common_map.')
    """
    namespace = "ckanext.spatial.common_map."
    return dict(
        [
            (k.replace(namespace, ""), v)
            for k, v in toolkit.config.items()
            if k.startswith(namespace)
        ]
    )


def get_shapefile_viewer_config():
    """
        Returns a dict with all configuration options related to the
        Shapefile viewer (ie those starting with 'ckanext.geoview.shp_viewer.')
    """
    namespace = "ckanext.geoview.shp_viewer."
    return dict(
        [
            (k.replace(namespace, ""), v)
            for k, v in toolkit.config.items()
            if k.startswith(namespace)
        ]
    )


def get_max_file_size():
    return _get_positive_int_config(
        "ckanext.geoview.geojson.max_file_size", GEOJSON_MAX_FILE_SIZE
    )


def get_max_features():
    return _get_positive_int_config(
        "ckanext.geoview.geojson.max_features", GEOJSON_MAX_FEATURES
    )


def get_max_coordinates():
    return _get_positive_int_config(
        "ckanext.geoview.geojson.max_coordinates", GEOJSON_MAX_COORDINATES
    )


def get_service_proxy_max_file_size():
    max_file_size_mb = _get_positive_int_config(
        "ckanext.geoview.service_proxy.max_file_size_mb",
        SERVICE_PROXY_MAX_FILE_SIZE_MB,
    )
    return max_file_size_mb * 1024 * 1024


def get_service_proxy_total_timeout():
    override = toolkit.config.get(SERVICE_PROXY_TIMEOUT_OVERRIDE, "ini")
    if override in (None, "", "ini"):
        return toolkit.config.get(
            "ckanext.geoview.service_proxy.total_timeout", SERVICE_PROXY_TOTAL_TIMEOUT
        )
    return override


def get_service_proxy_timeout_options():
    inherit = {"value": "ini", "text": toolkit._("Χρήση ρύθμισης εγκατάστασης (ini)")}
    return [inherit] + [{"value": seconds} for seconds in SERVICE_PROXY_TIMEOUT_CHOICES]


def get_service_proxy_connect_timeout():
    return _get_positive_int_config(
        "ckanext.geoview.service_proxy.connect_timeout",
        SERVICE_PROXY_CONNECT_TIMEOUT,
        SERVICE_PROXY_MAX_CONNECT_TIMEOUT,
    )


def get_service_proxy_read_timeout():
    return _get_positive_int_config(
        "ckanext.geoview.service_proxy.read_timeout",
        SERVICE_PROXY_READ_TIMEOUT,
        SERVICE_PROXY_MAX_READ_TIMEOUT,
    )


def get_service_proxy_max_redirects():
    return _get_positive_int_config(
        "ckanext.geoview.service_proxy.max_redirects",
        SERVICE_PROXY_MAX_REDIRECTS,
        SERVICE_PROXY_MAX_REDIRECT_LIMIT,
    )


def _get_positive_int_config(config_key, default, maximum=None):
    value = toolkit.config.get(config_key)
    if value is None or (hasattr(value, "strip") and not value.strip()):
        return default

    try:
        value = int(value)
    except (TypeError, ValueError):
        return default

    if value <= 0:
        return default
    if maximum is not None:
        return min(value, maximum)
    return value


def get_openlayers_viewer_config():
    """
        Returns a dict with all configuration options related to the
        OpenLayers viewer (ie those starting with 'ckanext.geoview.ol_viewer.')
    """
    namespace = "ckanext.geoview.ol_viewer."
    return dict(
        [
            (k.replace(namespace, ""), v)
            for k, v in toolkit.config.items()
            if k.startswith(namespace)
        ]
    )


def load_basemaps(basemapsFile):

    try:
        with open(basemapsFile) as config_file:
            basemapsConfig = json.load(config_file)
    except Exception as inst:
        msg = "Couldn't read basemaps config from %r: %s" % (
            basemapsFile,
            inst,
        )
        raise Exception(msg)

    return basemapsConfig


def get_proxified_service_url(data_dict):
    """
    :param data_dict: contains a resource and package dict
    :type data_dict: dictionary
    """
    url = toolkit.url_for(
        action="proxy_service",
        controller='service_proxy',
        id=data_dict["package"]["name"],
        resource_id=data_dict["resource"]["id"],
    )
    log.debug("Proxified url is {0}".format(url))
    return url
