# encoding: utf-8

import ipaddress
from logging import getLogger

from flask import Blueprint, make_response

import ckan.logic as logic
from ckan.common import config, _
from ckan.plugins.toolkit import abort, get_action, c
from ckan.types import Context, DataDict
from ckanext.resourceproxy import preview, safe_http
from ckanext.resourceproxy.response_policy import RESOURCE_MODE, Inspection, inspect_geojson

log = getLogger(__name__)


resource_proxy = Blueprint(u'resource_proxy', __name__)


def proxy_resource(context: Context, data_dict: DataDict):
    """Fetch a readable resource within the configured preview size limit."""
    resource_id = data_dict[u'resource_id']
    log.info("Proxify resource %s", resource_id)
    try:
        resource = get_action(u'resource_show')(context, {u'id': resource_id})
    except (logic.NotFound, logic.NotAuthorized):
        return abort(404, _(u'Resource not found'))
    url = resource[u'url']

    timeout = config.get('ckan.resource_proxy.timeout')
    max_file_size = config.get('ckan.resource_proxy.max_file_size')
    proxy = config.get('ckan.download_proxy')
    user_agent = config.get('ckan.resource_proxy.user_agent')
    headers = {'User-Agent': str(user_agent)} if user_agent else {}
    mode = config.get(RESOURCE_MODE, "audit")
    inspection = Inspection("resource", "geojson", ("geojson",), inspect_geojson,
                            resource_format=resource.get("format") or "")

    try:
        configured = config.get('ckan.resource_proxy.blocked_networks')
        networks = [] if proxy else [ipaddress.ip_network(cidr) for cidr in configured or ()]
        exceptions = preview.allowed_ports(config.get('ckan.resource_proxy.allowed_host_ports'))
        options = dict(url=url, timeout=timeout, headers=headers, blocked_networks=networks,
                       allowed_host_ports=exceptions, proxy=proxy, max_file_size=max_file_size,
                       chunk_size=config['ckan.resource_proxy.chunk_size'], inspection=inspection)
        content_type, _encoding, body = preview.run_preview(
            safe_http.fetch_preview, options, config.get('ckan.resource_proxy.total_timeout', 100))
    except (ValueError, TypeError):
        log.error("Invalid resource proxy configuration")
        return abort(503, detail='Invalid resource proxy configuration.')
    except preview.PreviewError as exc:
        log.warning("Resource proxy resource=%s host=%s port=%s elapsed=%.3fs status=%s reason=%s",
                    resource_id, exc.host, exc.port, exc.elapsed, exc.status, exc.reason)
        error = inspection.transport_error(resource_id, mode, exc)
        if error is not None:
            return error
        return abort(exc.status, detail=str(exc))
    return inspection.respond(resource_id, mode, make_response(body), content_type)


def proxy_view(id: str, resource_id: str):
    data_dict = {u'resource_id': resource_id}
    context: Context = {'user': c.user}
    return proxy_resource(context, data_dict)


resource_proxy.add_url_rule(
    u'/dataset/<id>/resource/<resource_id>/proxy', view_func=proxy_view
)
