import pytest

import ckan.model as model
from ckan.lib import search
from ckan.plugins import toolkit as tk
from ckan.tests import factories, helpers


pytestmark = pytest.mark.usefixtures("with_plugins", "clean_db", "clean_index")


@pytest.mark.usefixtures("portal_ui")
@pytest.mark.parametrize("status", ["approved", "pending", "rejected", None], ids=[
    "approved", "pending", "rejected", "legacy-without-status",
])
def test_showcase_read_permissions_by_role(app, status):
    creator = factories.User()
    moderator = factories.User()
    helpers.call_action("ckanext_showcase_admin_add", username=moderator["name"])
    record = factories.Dataset(type="showcase", user=creator, approval_status="pending")
    if status in ("approved", "rejected"):
        tk.get_action("ckanext_showcase_update")(
            {"user": moderator["name"]}, {"id": record["id"], "approval_status": status},
        )
    elif status is None:
        del model.Package.get(record["id"]).extras["approval_status"]
        model.Session.commit()
    assert model.Package.get(record["id"]).extras.get("approval_status") == status

    users = {
        "anonymous": "",
        "other": factories.User()["name"],
        "creator": creator["name"],
        "moderator": moderator["name"],
        "sysadmin": factories.Sysadmin()["name"],
    }
    expected = {
        "anonymous": status == "approved",
        "other": status == "approved",
        "creator": True,
        "moderator": True,
        "sysadmin": True,
    }
    permissions = {}
    for role, username in users.items():
        try:
            permissions[role] = tk.check_access("package_show", {"user": username}, {"id": record["id"]})
        except tk.NotAuthorized:
            permissions[role] = False
    assert permissions == expected

    for role, username in users.items():
        for action in ("package_show", "ckanext_showcase_show"):
            for reference in (record["id"], record["name"]):
                response = app.get(
                    "/api/3/action/" + action, query_string={"id": reference},
                    extra_environ={"REMOTE_USER": username}, follow_redirects=False,
                )
                assert response.status_code == (200 if expected[role] else 403), (role, action, reference)
                assert response.json["success"] is expected[role]
                if expected[role]:
                    assert response.json["result"]["id"] == record["id"]
                else:
                    assert "result" not in response.json
                    assert record["notes"] not in response.body


def test_current_approval_takes_precedence_over_indexed_approval():
    record = factories.Dataset(type="showcase", approval_status="approved")
    reference = {"id": record["id"]}
    show = tk.get_action("package_show")
    assert show({"user": ""}, reference)["id"] == record["id"]
    # Change only the stored status so Solr still has its approved snapshot.
    indexed = search.show(record["id"])
    status_row = model.Session.query(model.PackageExtra).filter_by(
        package_id=record["id"], key="approval_status", state="active",
    )
    assert status_row.update({"value": "rejected"}, synchronize_session=False) == 1
    model.Session.commit()
    assert status_row.with_entities(model.PackageExtra.value).scalar() == "rejected"
    assert search.show(record["id"])["data_dict"] == indexed["data_dict"]

    with pytest.raises(tk.NotAuthorized):
        tk.check_access("package_show", {"user": ""}, reference)
    with pytest.raises(tk.NotAuthorized):
        show({"user": ""}, reference)


def test_subsequent_authorization_uses_the_requested_package():
    public = factories.Dataset()
    pending = factories.Dataset(type="showcase", approval_status="pending")
    context = {"user": ""}
    assert tk.get_action("package_show")(context, {"id": public["id"]})["id"] == public["id"]
    before = context.copy()
    with pytest.raises(tk.NotAuthorized):
        tk.check_access("package_show", context, {"id": pending["name"]})
    assert context == before
    assert tk.check_access("package_show", context, {"id": public["id"]})
    trusted = tk.get_action("package_show")({"ignore_auth": True}, {"id": pending["id"]})
    assert trusted["id"] == pending["id"]


def test_core_package_and_resource_permissions_are_preserved():
    member = factories.User()
    organization = factories.Organization(users=[{"name": member["name"], "capacity": "editor"}])
    private = factories.Dataset(owner_org=organization["id"], private=True)
    resource = factories.Resource(package_id=private["id"])
    for action, identifier in (("package_show", private["id"]), ("resource_show", resource["id"])):
        with pytest.raises(tk.NotAuthorized):
            tk.check_access(action, {"user": ""}, {"id": identifier})
        assert tk.get_action(action)({"user": member["name"]}, {"id": identifier})["id"] == identifier
    with pytest.raises(tk.ObjectNotFound):
        tk.get_action("package_show")({"user": ""}, {"id": "missing-package"})


def test_resource_read_uses_the_parent_showcase_permission():
    creator = factories.User()
    record = factories.Dataset(
        type="showcase", user=creator, approval_status="pending",
        resources=[{"name": "Example table", "url": "https://example.test/table.csv"}],
    )
    reference = {"id": record["resources"][0]["id"]}
    with pytest.raises(tk.NotAuthorized):
        tk.check_access("resource_show", {"user": ""}, reference)
    with pytest.raises(tk.NotAuthorized):
        tk.get_action("resource_show")({"user": ""}, reference)
    assert tk.get_action("resource_show")({"user": creator["name"]}, reference)["id"] == reference["id"]


def test_showcase_admin_still_needs_core_permission_for_a_private_showcase():
    moderator = factories.User()
    helpers.call_action("ckanext_showcase_admin_add", username=moderator["name"])
    organization = factories.Organization()
    record = factories.Dataset(type="showcase", approval_status="approved")
    # The current Showcase form does not expose package privacy.
    stored = model.Package.get(record["id"])
    stored.owner_org = organization["id"]
    stored.private = True
    model.Session.commit()
    with pytest.raises(tk.NotAuthorized):
        tk.check_access("package_show", {"user": moderator["name"]}, {"id": record["id"]})
