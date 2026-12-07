# encoding: utf-8

from io import BytesIO
import socket
import time
from unittest.mock import patch

import pytest
import urllib3
import requests
import json
import responses

from ckan.common import config
from ckan.tests import factories, helpers

from ckanext.resourceproxy import preview
import ckanext.resourceproxy.plugin as proxy


JSON_STRING = json.dumps({
    "a": "foo",
    "bar": "yes, I'm proxied",
    "b": 42})


@pytest.fixture
def inline_transport(monkeypatch):
    # These route tests mock DNS/Requests in the pytest process. The process
    # boundary is exercised separately against the real preview supervisor.
    def run(fetch, options, seconds):
        deadline = preview.Deadline(time.monotonic() + float(seconds))
        content_type, encoding, data = fetch(deadline, lambda host, port: None, **options)
        return content_type, encoding, bytes(data)
    monkeypatch.setattr(preview, "run_preview", run)


@pytest.mark.ckan_config('ckan.plugins', 'resource_proxy')
@pytest.mark.usefixtures("clean_db", "with_plugins", "inline_transport")
@pytest.mark.ckan_config('ckan.download_proxy', 'http://proxy.example.test:3128')
class TestProxyPrettyfied(object):

    @pytest.fixture(autouse=True)
    def initial_data(self, clean_db, with_request_context):
        ''' We need to create the data before mocking the URLs '''
        self.url = 'http://www.ckan.org/static/example.json'
        self.dataset = factories.Dataset()
        self.resource = factories.Resource(
            package_id=self.dataset['id'],
            url=self.url
            )

    def mock_out_urls(self, *args, **kwargs):
        responses.add(responses.GET, *args, **kwargs)
        kwargs.pop("body", None)
        responses.add(responses.HEAD, *args, **kwargs)

    @responses.activate
    def test_resource_proxy_on_200(self):
        self.mock_out_urls(
            self.url,
            content_type='application/json',
            body=JSON_STRING)

        url = self.resource['url']
        result = requests.get(url, timeout=30)

        assert result.status_code == 200, result.status_code
        assert b"yes, I'm proxied" in result.content

    @responses.activate
    def test_resource_proxy_on_404(self, app):
        self.mock_out_urls(
            self.url,
            body="I'm not here",
            content_type='application/json',
            status=404)

        url = self.resource['url']
        result = requests.get(url, timeout=30)
        assert result.status_code == 404, result.status_code

        proxied_url = proxy.get_proxified_resource_url({
            'package': self.dataset,
            'resource': self.resource
        })
        result = app.get(proxied_url)
        # we expect a 409 because the resourceproxy got an error (404)
        # from the server
        assert result.status_code == 409
        assert '404' in result.body

    @responses.activate
    def test_large_file(self, app, ckan_config):
        cl = ckan_config.get(u'ckan.resource_proxy.max_file_size') + 1
        self.mock_out_urls(
            self.url,
            headers={'Content-Length': str(cl)},
            body='c' * cl)

        proxied_url = proxy.get_proxified_resource_url({
            'package': self.dataset,
            'resource': self.resource
        })
        result = app.get(proxied_url)
        assert result.status_code == 409
        assert b'too large' in result.data

    @responses.activate
    def test_large_file_streaming(self, app, ckan_config):
        cl = ckan_config.get(u'ckan.resource_proxy.max_file_size') + 1
        self.mock_out_urls(
            self.url,
            stream=True,
            body='c' * cl)

        proxied_url = proxied_url = proxy.get_proxified_resource_url({
            'package': self.dataset,
            'resource': self.resource
        })
        result = app.get(proxied_url)
        assert result.status_code == 409
        assert b'too large' in result.data

    @responses.activate
    def test_invalid_url(self, app):
        responses.add_passthru(config['solr_url'])
        self.resource = helpers.call_action(
            'resource_patch',
            {},
            id=self.resource['id'],
            url='http:invalid_url'
        )

        proxied_url = proxied_url = proxy.get_proxified_resource_url({
            'package': self.dataset,
            'resource': self.resource
        })

        result = app.get(proxied_url)
        assert result.status_code == 409
        assert b'Invalid URL' in result.data

    @responses.activate
    def test_non_existent_url(self, app):
        responses.add_passthru(config["solr_url"])
        self.resource = helpers.call_action(
            'resource_patch',
            {},
            id=self.resource['id'],
            url='http://nonexistent.example.com'
        )

        proxied_url = proxied_url = proxy.get_proxified_resource_url({
            'package': self.dataset,
            'resource': self.resource
        })
        responses.add(responses.HEAD, self.resource["url"],
                      body=requests.ConnectionError("origin unavailable"))
        result = app.get(proxied_url)
        assert result.status_code == 502
        assert b'connection error' in result.data

    def test_proxied_resource_url_proxies_http_and_https_by_default(self):
        http_url = 'http://ckan.org'
        https_url = 'https://ckan.org'

        for url in [http_url, https_url]:
            self.resource['url'] = url
            proxied_url = proxy.get_proxified_resource_url({
                'package': self.dataset,
                'resource': self.resource
            })
            assert proxied_url != url, proxied_url

    def test_resource_url_doesnt_proxy_non_http_or_https_urls_by_default(self):
        schemes = ['file', 'ws']

        for scheme in schemes:
            url = '%s://ckan.org' % scheme
            self.resource['url'] = url
            non_proxied_url = proxied_url = proxy.get_proxified_resource_url({
                'package': self.dataset,
                'resource': self.resource
            })

            proxied_url = proxied_url = proxy.get_proxified_resource_url({
                'package': self.dataset,
                'resource': self.resource
                }, scheme
            )

            assert non_proxied_url == url, non_proxied_url
            assert proxied_url != url, proxied_url


@pytest.mark.ckan_config("ckan.plugins", "resource_proxy")
@pytest.mark.ckan_config("ckan.download_proxy", "")
@pytest.mark.usefixtures("clean_db", "with_plugins", "inline_transport")
class TestDirectResourceProxy:
    @pytest.fixture
    def preview_url(self):
        dataset = factories.Dataset()
        resource = factories.Resource(
            package_id=dataset["id"], url="https://maps.example.org/features")
        return proxy.get_proxified_resource_url(
            {"package": dataset, "resource": resource})

    def test_geojson_preview(self, app, preview_url):
        body = b'{"type":"FeatureCollection","features":[]}'

        def reply(method, path, **kwargs):
            return urllib3.response.HTTPResponse(
                status=head_status if method == "HEAD" else 200,
                headers={"Content-Type": "application/geo+json"},
                body=BytesIO(body if method == "GET" else b""), preload_content=False)

        for head_status in (200, 400, 403, 405):
            with patch("ckanext.resourceproxy.safe_http.public_addresses",
                       return_value=["8.8.8.8"]), patch.object(urllib3, "HTTPSConnectionPool") as pools:
                pools.return_value.urlopen.side_effect = reply
                result = app.get(preview_url)
            assert result.status_code == 200
            assert result.headers["Content-Type"] == "application/geo+json"
            assert result.data == body
            assert [c.args[0] for c in pools.return_value.urlopen.call_args_list] == ["HEAD", "GET"]
            assert pools.return_value.close.call_count == 2

    @pytest.mark.ckan_config("ckan.resource_proxy.blocked_networks", ["8.8.8.0/24"])
    def test_organization_network_denied(self, app, preview_url):
        original = socket.getaddrinfo

        def resolve(host, port, *args, **kwargs):
            if host == "maps.example.org":
                return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("8.8.8.8", port))]
            return original(host, port, *args, **kwargs)

        with patch.object(socket, "getaddrinfo", side_effect=resolve), patch.object(
                urllib3, "HTTPSConnectionPool") as pools:
            result = app.get(preview_url)
        assert result.status_code == 409
        pools.assert_not_called()

    def test_private_resource_requires_access_before_fetch(self, app):
        org = factories.Organization()
        dataset = factories.Dataset(private=True, owner_org=org["id"])
        resource = factories.Resource(package_id=dataset["id"], url="https://maps.example.org/file")
        with patch("ckanext.resourceproxy.safe_http.direct_request") as fetch:
            result = app.get(proxy.get_proxified_resource_url(
                {"package": dataset, "resource": resource}))
        assert result.status_code == 404
        fetch.assert_not_called()
