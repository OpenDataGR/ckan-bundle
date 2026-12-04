# encoding: utf-8

import ipaddress
from logging import getLogger
from urllib.parse import urlsplit

from flask import Blueprint, make_response
import requests
from urllib3.exceptions import ReadTimeoutError

import ckan.logic as logic
from ckan.common import config, _
from ckan.plugins.toolkit import abort, get_action, c
from ckan.types import Context, DataDict
from ckanext.resourceproxy import safe_http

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

    networks = []
    if not proxy:
        try:
            configured = config.get('ckan.resource_proxy.blocked_networks')
            networks = [ipaddress.ip_network(cidr) for cidr in configured or ()]
        except ValueError:
            log.error("Invalid ckan.resource_proxy.blocked_networks configuration")
            return abort(503, detail='Invalid resource proxy configuration.')

    def fetch(method):
        if proxy:
            # This deployment delegates destination filtering to its proxy.
            try:
                parts = urlsplit(url)
            except ValueError as error:
                raise safe_http.UnsafeProxyUrl("invalid HTTP(S) URL") from error
            if not parts.netloc or parts.scheme not in ('http', 'https'):
                raise safe_http.UnsafeProxyUrl("invalid HTTP(S) URL")
            return requests.request(
                method, url, timeout=timeout, headers=headers, stream=True,
                proxies={'http': proxy, 'https': proxy},
                allow_redirects=method == 'GET',
            )
        return safe_http.direct_request(
            method, url, timeout=timeout, headers=headers,
            blocked_networks=networks,
        )

    def check_size(upstream):
        length = upstream.headers.get('content-length')
        # Treat malformed or missing lengths as unknown and count actual bytes.
        try:
            declared_size = int(length)
        except (TypeError, ValueError):
            return
        if declared_size > max_file_size:
            abort(409, detail='Content is too large to be proxied.')

    try:
        # Some services support downloads but reject HEAD.
        with fetch('HEAD') as upstream:
            if upstream.status_code not in (400, 403, 405):
                upstream.raise_for_status()
                check_size(upstream)

        with fetch('GET') as upstream:
            upstream.raise_for_status()
            check_size(upstream)
            response = make_response()
            response.headers['content-type'] = upstream.headers.get(
                'content-type', 'application/octet-stream')
            size = 0
            chunk_size = config['ckan.resource_proxy.chunk_size']
            for chunk in upstream.iter_content(chunk_size):
                size += len(chunk)
                if size >= max_file_size:
                    return abort(409, detail='Content is too large to be proxied.')
                response.stream.write(chunk)
            return response
    except safe_http.UnsafeProxyUrl as error:
        log.warning("Resource proxy blocked resource=%s host=%s port=%s reason=%s",
                    resource_id, error.host, error.port, error)
        return abort(409, detail='Invalid URL or disallowed resource destination.')
    except requests.exceptions.HTTPError as error:
        details = 'Could not proxy resource.'
        if error.response is not None:
            details += ' Server responded with %s.' % error.response.status_code
        return abort(409, detail=details)
    except requests.Timeout:
        return abort(504, detail='Could not proxy resource: upstream timeout.')
    except requests.RequestException as error:
        # Requests wraps urllib3 timeouts while consuming a streamed body.
        if error.args and isinstance(error.args[0], ReadTimeoutError):
            return abort(504, detail='Could not proxy resource: upstream timeout.')
        return abort(502, detail='Could not proxy resource: upstream connection error.')


def proxy_view(id: str, resource_id: str):
    data_dict = {u'resource_id': resource_id}
    context: Context = {'user': c.user}
    return proxy_resource(context, data_dict)


resource_proxy.add_url_rule(
    u'/dataset/<id>/resource/<resource_id>/proxy', view_func=proxy_view
)
