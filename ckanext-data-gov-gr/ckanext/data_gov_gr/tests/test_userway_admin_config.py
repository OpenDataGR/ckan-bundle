from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup

from ckan import model
from ckan.common import config
from ckan.logic import ValidationError
from ckan.tests import factories, helpers


ENABLED = "accessibility.widget.enabled"
ACCOUNT = "userway.account.key"
WIDGET = "https://cdn.userway.org/widget.js"
ADMIN = "/ckan-admin/config"
CHECKBOX = f'input[type="checkbox"][name="{ENABLED}"]'
CONTROLS = f'#admin-config-form input[name="{ENABLED}"]:not([disabled])'

pytestmark = [
    pytest.mark.ckan_config("ckanext.matomo.domain", "analytics.example.test"),
    pytest.mark.ckan_config("ckanext.matomo.site_id", "1"),
    pytest.mark.ckan_config("ckan.plugins", "activity data_gov_gr pages showcase matomo"),
    pytest.mark.usefixtures("with_plugins", "clean_db"),
]


@pytest.fixture
def admin_headers(migrate_db_for):
    # Keep Alembic from disabling loggers used by later tests.
    with patch("logging.config.fileConfig"):
        for plugin in ("activity", "pages", "showcase"):
            migrate_db_for(plugin)
    return {"Authorization": factories.SysadminWithToken()["token"]}


def admin_page(app, headers):
    return BeautifulSoup(app.get(ADMIN, headers=headers, status=200).data, "html.parser")


def widget_scripts(app):
    page = BeautifulSoup(app.get("/about", status=200).data, "html.parser")
    assert page.select_one("footer.site-footer")
    return page.find_all("script", src=WIDGET)


@pytest.mark.ckan_config(ACCOUNT, "test-account")
@pytest.mark.ckan_config(ENABLED, "on")
def test_userway_toggle_updates_public_footer(app, admin_headers, monkeypatch, request):
    page = admin_page(app, admin_headers)
    checkbox = page.select_one("#dg-config-general " + CHECKBOX)
    assert checkbox.has_attr("checked")
    assert not checkbox.has_attr("disabled")
    assert page.find("label", attrs={"for": checkbox["id"]})
    assert not page.select_one(f'#admin-config-form [name="{ACCOUNT}"]')
    assert "test-account" not in str(page.select_one("#admin-config-form"))
    assert model.get_system_info(ENABLED) is None
    # CKAN loads saved settings before clean_db runs in the next pytest session.
    request.addfinalizer(lambda: model.delete_system_info(ENABLED))
    assert len(widget_scripts(app)) == 1

    for checked in (False, True):
        # Submit the controls in document order, like a browser.
        values = [
            field["value"]
            for field in page.select(CONTROLS)
            if field["type"] == "hidden" or checked
        ]
        app.post(
            ADMIN, headers=admin_headers, data={"save": "1", ENABLED: values},
            follow_redirects=False, status=302,
        )
        assert model.get_system_info(ENABLED) == str(checked)
        # Another worker should pick up the saved preference on its next request.
        monkeypatch.setitem(config, ENABLED, not checked)
        scripts = widget_scripts(app)
        if checked:
            assert len(scripts) == 1
            assert scripts[0]["data-account"] == "test-account"
            assert scripts[0].has_attr("defer")
        else:
            assert not scripts
        page = admin_page(app, admin_headers)
        assert page.select_one(CHECKBOX).has_attr("checked") is checked


@pytest.mark.ckan_config(ACCOUNT, "test-account")
def test_userway_defaults_off_and_account_is_ini_only(app, admin_headers):
    page = admin_page(app, admin_headers)
    checkbox = page.select_one(CHECKBOX)
    assert not checkbox.has_attr("checked")
    assert not checkbox.has_attr("disabled")
    assert not widget_scripts(app)
    with pytest.raises(ValidationError):
        helpers.call_action("config_option_update", **{ACCOUNT: "replacement"})
    assert config[ACCOUNT] == "test-account"
    assert model.get_system_info(ACCOUNT) is None


@pytest.mark.ckan_config(ENABLED, "true")
@pytest.mark.parametrize("account", ["", "   "])
def test_userway_missing_account_disables_control(app, admin_headers, monkeypatch, account):
    monkeypatch.setitem(config, ACCOUNT, account)
    page = admin_page(app, admin_headers)
    checkbox = page.select_one(CHECKBOX)
    assert checkbox.has_attr("disabled")
    assert not checkbox.has_attr("checked")
    assert "ckan.ini" in page.find(id=checkbox["aria-describedby"]).get_text()
    assert not page.select(CONTROLS)
    assert not widget_scripts(app)

    app.post(
        ADMIN, headers=admin_headers,
        data={"save": "1", "ckanext.data_gov_gr.botakis.enabled": "true"},
        follow_redirects=False, status=302,
    )
    assert model.get_system_info(ENABLED) is None
    assert model.get_system_info("ckanext.data_gov_gr.botakis.enabled") == "True"


@pytest.mark.ckan_config(ACCOUNT, "test-account")
@pytest.mark.ckan_config(ENABLED, "false")
def test_userway_preserves_unsaved_choice_on_validation_error(app, admin_headers):
    response = app.post(
        ADMIN, headers=admin_headers, status=200, follow_redirects=False,
        data={
            "save": "1",
            ENABLED: ["false", "true"],
            "ckanext.geoview.geojson.max_features": "-1",
        },
    )
    page = BeautifulSoup(response.data, "html.parser")
    assert page.select_one(CHECKBOX).has_attr("checked")
    assert model.get_system_info(ENABLED) is None
    assert not widget_scripts(app)
