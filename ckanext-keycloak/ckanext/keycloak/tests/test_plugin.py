"""Check the helper exposed to CKAN templates by the keycloak plugin."""

import pytest
import ckan.plugins.toolkit as tk


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.parametrize("configured, expected", [("true", True), ("false", False)])
def test_enable_internal_login(monkeypatch, configured, expected):
    monkeypatch.setitem(tk.config, "ckanext.keycloak.enable_ckan_internal_login", configured)
    assert tk.h.enable_internal_login() is expected
