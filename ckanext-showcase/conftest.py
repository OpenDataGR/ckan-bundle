# -*- coding: utf-8 -*-

import pytest
from ckan.plugins.toolkit import aslist

pytest_plugins = [
    'ckanext.showcase.tests.fixtures',
]


@pytest.fixture
def ckan_config(ckan_config, request, monkeypatch):
    """Keep local service settings and load the extensions used by this test."""
    if "portal_ui" in request.fixturenames:
        monkeypatch.setitem(ckan_config, "ckan.plugins",
                            "activity showcase qa relationships pages data_gov_gr keycloak matomo")
        monkeypatch.setitem(ckan_config, "ckanext.matomo.domain", "http://127.0.0.1:9")
        monkeypatch.setitem(ckan_config, "ckanext.matomo.site_id", "1")
    elif "with_plugins" in request.fixturenames and not any(
        mark.args[0] == "ckan.plugins" for mark in request.node.iter_markers("ckan_config")
    ) and "showcase" not in aslist(ckan_config.get("ckan.plugins")):
        monkeypatch.setitem(ckan_config, "ckan.plugins", "showcase")
    return ckan_config
