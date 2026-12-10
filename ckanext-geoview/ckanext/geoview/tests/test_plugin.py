import logging

import pytest

from ckan import plugins

from ckanext.geoview import plugin
from ckanext.geoview import utils


def test_plugin():
    """This is here just as a sanity test
    """
    p = plugin.OLGeoView()
    assert p


def test_service_proxy_max_file_size_defaults_to_three_mb(monkeypatch):
    monkeypatch.delitem(
        utils.toolkit.config,
        "ckanext.geoview.service_proxy.max_file_size_mb",
        raising=False,
    )

    assert utils.get_service_proxy_max_file_size() == 3 * 1024 * 1024


def test_service_proxy_max_file_size_reads_mb_config(monkeypatch):
    monkeypatch.setitem(
        utils.toolkit.config,
        "ckanext.geoview.service_proxy.max_file_size_mb",
        "10",
    )

    assert utils.get_service_proxy_max_file_size() == 10 * 1024 * 1024


def test_service_proxy_max_file_size_ignores_invalid_config(monkeypatch):
    monkeypatch.setitem(
        utils.toolkit.config,
        "ckanext.geoview.service_proxy.max_file_size_mb",
        "0",
    )

    assert utils.get_service_proxy_max_file_size() == 3 * 1024 * 1024


def test_service_proxy_network_defaults(monkeypatch):
    keys = (
        "ckanext.geoview.service_proxy.connect_timeout",
        "ckanext.geoview.service_proxy.read_timeout",
        "ckanext.geoview.service_proxy.max_redirects",
    )
    for key in keys:
        monkeypatch.delitem(utils.toolkit.config, key, raising=False)

    assert utils.get_service_proxy_connect_timeout() == 10
    assert utils.get_service_proxy_read_timeout() == 90
    assert utils.get_service_proxy_max_redirects() == 10


def test_service_proxy_network_config_is_read_and_capped(monkeypatch):
    monkeypatch.setitem(
        utils.toolkit.config,
        "ckanext.geoview.service_proxy.connect_timeout",
        "999",
    )
    monkeypatch.setitem(
        utils.toolkit.config,
        "ckanext.geoview.service_proxy.read_timeout",
        "999",
    )
    monkeypatch.setitem(
        utils.toolkit.config,
        "ckanext.geoview.service_proxy.max_redirects",
        "999",
    )

    assert utils.get_service_proxy_connect_timeout() == 60
    assert utils.get_service_proxy_read_timeout() == 300
    assert utils.get_service_proxy_max_redirects() == 20


def test_total_timeout_inherits_installation_until_overridden(monkeypatch):
    base = "ckanext.geoview.service_proxy.total_timeout"
    monkeypatch.delitem(utils.toolkit.config, base, raising=False)
    monkeypatch.delitem(utils.toolkit.config, utils.SERVICE_PROXY_TIMEOUT_OVERRIDE, raising=False)
    assert utils.get_service_proxy_total_timeout() == 100
    monkeypatch.setitem(utils.toolkit.config, base, "120")
    assert utils.get_service_proxy_total_timeout() == "120"
    monkeypatch.setitem(utils.toolkit.config, utils.SERVICE_PROXY_TIMEOUT_OVERRIDE, "100")
    assert utils.get_service_proxy_total_timeout() == "100"
    monkeypatch.setitem(utils.toolkit.config, utils.SERVICE_PROXY_TIMEOUT_OVERRIDE, "ini")
    assert utils.get_service_proxy_total_timeout() == "120"


@pytest.mark.skipif(not hasattr(plugins, "IConfigDeclaration"), reason="CKAN lacks config declarations")
@pytest.mark.usefixtures("with_plugins")
@pytest.mark.ckan_config("ckan.plugins", "geojson_view")
@pytest.mark.ckan_config("ckanext.geoview.geojson.max_file_size", "1048576")
@pytest.mark.ckan_config("ckanext.geoview.geojson.max_features", "100")
@pytest.mark.ckan_config("ckanext.geoview.geojson.max_coordinates", "5000")
@pytest.mark.ckan_config("ckanext.geoview.gapi_key", "test-gapi-key")
def test_geojson_config_declarations(caplog):
    with caplog.at_level(logging.WARNING, logger="ckan.common"):
        assert utils.get_max_file_size() == 1048576
        assert utils.get_max_features() == 100
        assert utils.get_max_coordinates() == 5000
        assert utils.toolkit.config.get("ckanext.geoview.gapi_key") == "test-gapi-key"
    for option in (
        "ckanext.geoview.geojson.max_file_size",
        "ckanext.geoview.geojson.max_features",
        "ckanext.geoview.geojson.max_coordinates",
        "ckanext.geoview.gapi_key",
    ):
        assert utils.toolkit.config.is_declared(option)
        assert "Option %s is not declared" % option not in caplog.messages


@pytest.mark.ckan_config(
    "ckanext.spatial.common_map.test.url", "https://tiles.example.test/{z}/{x}/{y}.png"
)
def test_basemap_service_reads_dynamic_url_without_warning(app, monkeypatch, caplog):
    """Το κλειδί του basemap είναι δυναμικό (ανά map_id) και δεν δηλώνεται·
    η ανάγνωσή του δεν πρέπει να γράφει «Option … is not declared»."""
    from ckanext.geoview import views

    # Χωρίς πραγματικό αίτημα προς τον server των tiles.
    monkeypatch.setattr(views.utils, "proxy_service_url", lambda req, url, map_id: url)
    with app.flask_app.test_request_context("/basemap_service/test"):
        with caplog.at_level(logging.WARNING, logger="ckan.common"):
            assert views.proxy_service_url("test") == "https://tiles.example.test/{z}/{x}/{y}.png"
    assert not [m for m in caplog.messages if "is not declared" in m]
