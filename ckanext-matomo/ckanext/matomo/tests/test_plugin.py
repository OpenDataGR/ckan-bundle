import logging
from unittest.mock import patch

import pytest
from flask import Flask
from ckan import plugins
from ckan.plugins.toolkit import config
from ckanext.matomo import tracking
from ckanext.matomo.matomo_api import MatomoAPI


@pytest.mark.usefixtures("clean_db")
def test_script_tag_present(app):
    resp = app.get('/')
    assert 'trackPageView' in resp


@pytest.mark.skipif(not hasattr(plugins, 'IConfigDeclaration'), reason='CKAN lacks config declarations')
@pytest.mark.usefixtures('with_plugins')
@pytest.mark.ckan_config('ckan.plugins', 'matomo')
@pytest.mark.ckan_config('ckanext.matomo.domain', 'https://analytics.example.test')
@pytest.mark.ckan_config('ckanext.matomo.api_domain', 'https://api.example.test/index.php')
@pytest.mark.ckan_config('ckanext.matomo.site_id', '19')
@pytest.mark.ckan_config('ckanext.matomo.token_auth', 'test-token')
@pytest.mark.ckan_config('ckanext.matomo.api_timeout', '3,10')
def test_matomo_config_declarations(caplog):
    settings = {
        'domain': 'https://analytics.example.test',
        'api_domain': 'https://api.example.test/index.php',
        'site_id': '19',
        'token_auth': 'test-token',
        'api_timeout': '3,10',
    }
    with caplog.at_level(logging.WARNING, logger='ckan.common'):
        for name, value in settings.items():
            option = 'ckanext.matomo.' + name
            assert config.is_declared(option)
            assert config.get(option) == value
            assert 'Option %s is not declared' % option not in caplog.messages
        # Το api_timeout μέσα από τον πραγματικό κώδικα ("connect,read").
        api = MatomoAPI('https://analytics.example.test', '19', 'test-token')
        assert api.request_timeout == (3, 10)
    assert 'Option ckanext.matomo.api_timeout is not declared' not in caplog.messages


@pytest.mark.parametrize('token', [None, '', 'test-token'])
def test_tracking_includes_visitor_ip_only_with_token(monkeypatch, token):
    monkeypatch.setitem(config, 'ckanext.matomo.token_auth', token)
    headers = {'User-Agent': 'test-client', 'X-Forwarded-For': '192.0.2.1'}
    with Flask(__name__).test_request_context('/', headers=headers):
        with patch.object(tracking.tracking_executor, 'submit') as submit:
            tracking.post_analytics('API', 'test', 'test')
    event = submit.call_args[0][1]
    if token:
        assert event['cip'] == '192.0.2.1'
    else:
        assert 'cip' not in event
