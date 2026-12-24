"""Independent, reversible runtime switches in the deployed admin template."""
from unittest.mock import patch

from bs4 import BeautifulSoup
import pytest

from ckan import model
from ckan.common import config
from ckan.logic import ValidationError
from ckan.tests import factories, helpers
from ckanext.geoview.service_policy import SERVICE_MODE
from ckanext.resourceproxy.response_policy import RESOURCE_MODE


@pytest.mark.ckan_config("ckanext.matomo.domain", "analytics.example.test")
@pytest.mark.ckan_config("ckanext.matomo.site_id", "1")
@pytest.mark.ckan_config("ckan.plugins", "activity data_gov_gr resource_proxy geo_view pages showcase matomo")
@pytest.mark.usefixtures("with_plugins", "clean_db")
def test_admin_proxy_modes(app, monkeypatch, migrate_db_for, request):
    with patch("logging.config.fileConfig"):
        for plugin in ("activity", "pages", "showcase"):
            migrate_db_for(plugin)
    headers = {"Authorization": factories.SysadminWithToken()["token"]}
    url = "/ckan-admin/config"
    keys = (RESOURCE_MODE, SERVICE_MODE)
    for key in keys:
        request.addfinalizer(lambda name=key: model.delete_system_info(name))

    def verify(core, service):
        page = BeautifulSoup(app.get(url, headers=headers, status=200).data, "html.parser")
        for key, mode in zip(keys, (core, service)):
            field = page.find("select", attrs={"name": key})
            assert [option["value"] for option in field.select("option")] == ["audit", "basic", "strict"]
            assert field.select_one("option[selected]")["value"] == mode
            assert config[key] == mode

    verify("audit", "audit")
    for key, mode, core, service in [
        (RESOURCE_MODE, "strict", "strict", "audit"),
        (SERVICE_MODE, "basic", "strict", "basic"),
        (SERVICE_MODE, "strict", "strict", "strict"),
        (RESOURCE_MODE, "audit", "audit", "strict"),
        (SERVICE_MODE, "audit", "audit", "audit"),
    ]:
        app.post(url, headers=headers, data={"save": "1", key: mode},
                 follow_redirects=False, status=302)
        assert model.get_system_info(key) == mode
        monkeypatch.setitem(config, key, "stale")
        verify(core, service)
    for key in keys:
        for invalid in ("", "off"):
            with pytest.raises(ValidationError):
                helpers.call_action("config_option_update", **{key: invalid})
        assert model.get_system_info(key) == "audit"
