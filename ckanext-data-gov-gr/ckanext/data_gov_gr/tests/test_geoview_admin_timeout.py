from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup

from ckan import model
from ckan.common import config
from ckan.logic import ValidationError
from ckan.tests import factories, helpers
from ckanext.geoview import utils


@pytest.mark.ckan_config("ckanext.matomo.domain", "analytics.example.test")
@pytest.mark.ckan_config("ckanext.matomo.site_id", "1")
@pytest.mark.ckan_config("ckan.plugins", "activity data_gov_gr geo_view pages showcase matomo")
@pytest.mark.usefixtures("with_plugins", "clean_db")
def test_admin_timeout_selection(app, monkeypatch, migrate_db_for):
    # Keep Alembic from disabling loggers used by later tests.
    with patch("logging.config.fileConfig"):
        migrate_db_for("activity")
        migrate_db_for("pages")
        migrate_db_for("showcase")
    key = utils.SERVICE_PROXY_TIMEOUT_OVERRIDE
    base = "ckanext.geoview.service_proxy.total_timeout"
    monkeypatch.setitem(config, base, "45")
    headers = {"Authorization": factories.SysadminWithToken()["token"]}
    url = "/ckan-admin/config"

    def field():
        page = app.get(url, headers=headers)
        return BeautifulSoup(page.data, "html.parser").find("select", attrs={"name": key})

    def save(value):
        app.post(url, headers=headers, data={"save": "1", key: value}, follow_redirects=False, status=302)

    select = field()
    assert [o["value"] for o in select.select("option")] == [
        "ini", "15", "25", "30", "45", "60", "100"
    ]
    assert select.select_one("option[selected]")["value"] == "ini"
    assert str(utils.get_service_proxy_total_timeout()) == "45"
    assert "45 s" in select.find_next("p").get_text()

    save("100")
    assert model.get_system_info(key) == "100"
    assert field().select_one("option[selected]")["value"] == "100"
    assert str(utils.get_service_proxy_total_timeout()) == "100"
    for value in ("0", "120", "999", "30.5", "arbitrary"):
        with pytest.raises(ValidationError):
            helpers.call_action("config_option_update", **{key: value})
    assert model.get_system_info(key) == "100"

    helpers.call_action("config_option_update", **{key: 25})
    # Simulate the stale value held by a worker that did not handle the update.
    monkeypatch.setitem(config, key, "100")
    assert field().select_one("option[selected]")["value"] == "25"
    assert str(utils.get_service_proxy_total_timeout()) == "25"

    save("ini")
    assert field().select_one("option[selected]")["value"] == "ini"
    assert str(utils.get_service_proxy_total_timeout()) == "45"
    monkeypatch.setitem(config, base, "60")
    assert str(utils.get_service_proxy_total_timeout()) == "60"
