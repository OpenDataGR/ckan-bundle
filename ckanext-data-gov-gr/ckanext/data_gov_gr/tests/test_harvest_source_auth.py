from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from bs4 import BeautifulSoup

from ckan.tests import factories, helpers
from ckanext.harvest.model import HarvestJob

from ckanext.data_gov_gr import plugin
from ckanext.data_gov_gr.logic import auth


MODE = auth.HARVEST_SOURCE_MANAGEMENT_MODE_CONFIG


def _allowed(context, data_dict):
    return {"success": True, "marker": "upstream"}


@pytest.fixture
def checks(monkeypatch):
    monkeypatch.setitem(auth.toolkit.config, MODE, "sysadmin_only")
    monkeypatch.setattr(auth.authz, "is_sysadmin", lambda user: user == "root")
    monkeypatch.setattr(plugin.plugins, "plugin_loaded", lambda name: name == "harvest")
    return plugin.DataGovGrPlugin().get_auth_functions()


@pytest.mark.parametrize("name", [
    "harvest_source_create", "harvest_source_update", "harvest_source_patch",
    "harvest_source_delete", "harvest_source_clear", "harvest_source_reindex",
    "harvest_job_create", "harvest_send_job_to_gather_queue", "harvest_job_abort",
])
def test_management_chains(checks, name):
    assert checks[name].__name__ == name
    assert checks[name].chained_auth_function
    result = checks[name](_allowed, {"user": "editor"}, {"id": "source"})
    assert result["success"] is False


@pytest.mark.parametrize("mode,context", [
    ("sysadmin_only", {"user": "root"}),
    ("sysadmin_only", {"user": "worker", "ignore_auth": True}),
    ("ckan_default", {"user": "editor"}),
])
def test_management_delegates_to_ckan(checks, monkeypatch, mode, context):
    monkeypatch.setitem(auth.toolkit.config, MODE, mode)
    result = checks["harvest_source_create"](_allowed, context, {})
    assert result == {"success": True, "marker": "upstream"}


def test_invalid_mode_fails_closed(checks, monkeypatch):
    monkeypatch.setitem(auth.toolkit.config, MODE, "unexpected")
    result = checks["harvest_source_create"](_allowed, {"user": "editor"}, {})
    assert not result["success"]
    assert "invalid" in result["msg"].lower()


def test_without_harvest_plugin_only_core_chains_are_registered(monkeypatch):
    monkeypatch.setattr(plugin.plugins, "plugin_loaded", lambda name: False)
    registered = plugin.DataGovGrPlugin().get_auth_functions()
    assert not any(name.startswith("harvest_") for name in registered)
    assert "package_update" in registered


@pytest.mark.parametrize("name", ["package_create", "package_update"])
def test_create_or_convert_package(checks, monkeypatch, name):
    monkeypatch.setattr(auth.model.Package, "get", lambda id: SimpleNamespace(type="dataset"))
    context = {"user": "editor"}
    assert checks[name].auth_allow_anonymous_access
    denied = checks[name](_allowed, context, {"type": "harvest", "id": "pkg"})
    allowed = checks[name](_allowed, context, {"type": "dataset", "id": "pkg"})
    assert not denied["success"]
    assert allowed == {"success": True, "marker": "upstream"}


@pytest.mark.parametrize("name", ["package_update", "package_patch", "package_delete"])
def test_package_change_checks_stored_type_by_requested_id(checks, monkeypatch, name):
    get_package = Mock(return_value=SimpleNamespace(type="harvest"))
    monkeypatch.setattr(auth.model.Package, "get", get_package)
    context = {"user": "editor", "package": SimpleNamespace(type="dataset")}
    result = checks[name](_allowed, context, {"id": "source", "type": "dataset"})
    assert not result["success"]
    get_package.assert_called_once_with("source")


@pytest.mark.parametrize("name", ["harvest_job_show", "harvest_job_list"])
def test_job_read_uses_upstream_permissions_only_during_read(checks, monkeypatch, name):
    get_package = Mock(return_value=SimpleNamespace(type="harvest"))
    monkeypatch.setattr(auth.model.Package, "get", get_package)
    context = {"user": "editor"}
    source = {"id": "source"}

    def upstream(ctx, data):
        return checks["package_update"](_allowed, ctx, source)

    assert checks[name](upstream, context, {}) == _allowed(context, source)
    get_package.assert_not_called()
    assert not checks["harvest_source_update"](_allowed, context, source)["success"]
    with pytest.raises(auth.toolkit.NotAuthorized):
        checks[name](Mock(side_effect=auth.toolkit.NotAuthorized), context, {})
    assert not checks["package_update"](_allowed, context, source)["success"]


def test_ckan_default_skips_local_package_and_bulk_lookups(checks, monkeypatch):
    monkeypatch.setitem(auth.toolkit.config, MODE, "ckan_default")
    monkeypatch.setattr(auth.model.Package, "get", Mock())
    monkeypatch.setattr(auth.model.Session, "query", Mock())
    context = {"user": "editor"}
    assert checks["package_update"](_allowed, context, {"id": "source"})["success"]
    assert checks["bulk_update_public"](_allowed, context, {"datasets": ["source"]})["success"]
    auth.model.Package.get.assert_not_called()
    auth.model.Session.query.assert_not_called()


@pytest.mark.parametrize("name", ["bulk_update_delete", "bulk_update_private", "bulk_update_public"])
def test_bulk_checks_organization_before_looking_up_sources(checks, monkeypatch, name):
    monkeypatch.setattr(auth.model.Session, "query", Mock())
    denied = {"success": False, "msg": "upstream"}
    upstream = Mock(return_value=denied)
    data = {"org_id": "org", "datasets": "invalid"}
    assert checks[name](upstream, {"user": "member"}, data) is denied
    upstream.assert_called_once()
    auth.model.Session.query.assert_not_called()


@pytest.mark.ckan_config("ckanext.matomo.domain", "analytics.example.test")
@pytest.mark.ckan_config("ckanext.matomo.site_id", "1")
@pytest.mark.ckan_config(
    "ckan.plugins", "activity harvest wms_capabilities_harvester data_gov_gr pages showcase matomo"
)
@pytest.mark.usefixtures("with_plugins", "clean_db")
def test_running_job_permissions(app, migrate_db_for, monkeypatch):
    with patch("logging.config.fileConfig"):
        migrate_db_for("activity")
        migrate_db_for("harvest")
        migrate_db_for("pages")
    monkeypatch.setattr("ckan.lib.search.dispatch_by_operation", lambda *a, **kw: None)
    monkeypatch.setitem(auth.toolkit.config, MODE, "sysadmin_only")
    admin = factories.SysadminWithToken()
    users = [dict(factories.UserWithToken(), capacity=role)
             for role in ("editor", "admin", "member")]
    editor, org_admin, member = users
    org = factories.Organization(users=users)
    source = helpers.call_action(
        "harvest_source_create", context={"user": admin["name"]},
        name="permission-test", url="https://example.org/catalog",
        source_type="wms_capabilities_harvester", owner_org=org["id"],
    )
    job = helpers.call_action(
        "harvest_job_create", source_id=source["id"], run=False,
    )
    running = HarvestJob.get(job["id"])
    running.status = "Running"
    running.save()

    url = f"/harvest/{source['name']}/job"
    for path in (url, url + "/last"):
        app.get(path, headers={"Authorization": member["token"]}, status=403)
        for user in (editor, org_admin, admin):
            page = app.get(path, headers={"Authorization": user["token"]})
            header = BeautifulSoup(page.body, "html.parser").select_one("header.page-header")
            assert header.select_one('a[href$="/job"]')
            for selector in ('.fa-refresh', 'a[href$="/abort"]', 'a[href*="/clear/"]',
                             'a[href*="/admin/"]', 'a[href*="/edit/"]'):
                assert bool(header.select_one(selector)) == (user is admin), selector

    for user in (editor, org_admin):
        with pytest.raises(auth.toolkit.NotAuthorized):
            helpers.call_auth("harvest_job_create", {"user": user["name"]}, source_id=source["id"])
    with pytest.raises(auth.toolkit.NotAuthorized):
        helpers.call_auth("bulk_update_private", {"user": org_admin["name"]},
                          org_id=org["id"], datasets=[source["id"]])
