from urllib.parse import urlsplit

import pytest
from lxml import html
from werkzeug.datastructures import MultiDict

import ckan.model as model
from ckan.lib.helpers import url_for
from ckan.plugins import toolkit as tk
from ckan.tests import factories, helpers
from ckanext.showcase.logic.action import update


def _showcase_form(app, user, url):
    page = app.get(
        url, status=200, follow_redirects=False, extra_environ={"REMOTE_USER": user["name"]},
    )
    return html.fromstring(page.body).get_element_by_id("dataset-edit")


def _submit_showcase_form(app, user, url, form):
    data = MultiDict(form.form_values())
    data.add("save", "")
    return app.post(
        url, data=data, extra_environ={"REMOTE_USER": user["name"]},
        status=302, follow_redirects=False,
    )


@pytest.mark.ckan_config("ckan.plugins", "showcase")
@pytest.mark.usefixtures("with_plugins", "clean_db", "clean_index")
def test_creator_edit_stays_pending_until_moderator_approves(app, monkeypatch):
    """Submit each user's rendered form and read the saved state after each edit."""
    monkeypatch.setattr(update, "send_showcase_status_change_notifications", lambda *args: None)
    creator = factories.User()
    moderator = factories.User()
    helpers.call_action("ckanext_showcase_admin_add", username=moderator["name"])
    showcase = factories.Dataset(type="showcase", user=creator, approval_status="pending")
    edit_url = "/showcase/edit/" + showcase["name"]

    creator_form = _showcase_form(app, creator, edit_url)
    assert "approval_status" not in creator_form.fields
    creator_form.fields["title"] = "Updated by the creator"
    _submit_showcase_form(app, creator, edit_url, creator_form)
    saved = helpers.call_action("ckanext_showcase_show", id=showcase["id"])
    assert saved["title"] == "Updated by the creator"
    assert saved["approval_status"] == "pending"

    moderator_form = _showcase_form(app, moderator, edit_url)
    assert moderator_form.fields["approval_status"] == "pending"
    moderator_form.fields["approval_status"] = "approved"
    _submit_showcase_form(app, moderator, edit_url, moderator_form)
    saved = helpers.call_action("ckanext_showcase_show", id=showcase["id"])
    assert saved["title"] == "Updated by the creator"
    assert saved["approval_status"] == "approved"


@pytest.mark.usefixtures("portal_ui", "clean_index")
def test_submission_rejection_resubmission_and_publication(app, showcase_outbox):
    creator = factories.User()
    moderator = factories.User()
    helpers.call_action("ckanext_showcase_admin_add", username=moderator["name"])
    original_title = "Community garden map"
    revised_title = "Updated community garden map"
    new_url = url_for("showcase_blueprint.new")
    form = _showcase_form(app, creator, new_url)
    assert "approval_status" not in form.fields
    form.fields["title"] = original_title
    form.fields["name"] = "community-garden-map"
    form.fields["notes"] = "A map of community gardens."
    response = _submit_showcase_form(app, creator, new_url, form)

    record = model.Session.query(model.Package).filter_by(type="showcase", title=original_title).one()
    showcase_id = record.id
    edit_url = url_for("showcase_blueprint.edit", id=record.name)
    read_url = url_for("showcase_blueprint.read", id=record.name)
    assert urlsplit(response.location).path == url_for(
        "showcase_blueprint.manage_datasets", id=record.name,
    )

    def assert_state(status, title):
        model.Session.expire_all()
        stored = model.Package.get(showcase_id)
        assert stored.creator_user_id == creator["id"]
        assert stored.title == title
        assert stored.extras["approval_status"] == status
        index = app.get("/showcase", status=200, follow_redirects=False)
        links = html.fromstring(index.body).xpath("//a/@href")
        assert (read_url in links) == (status == "approved")

    def assert_creator_notified_once():
        recipients = [message["recipient_email"] for message in showcase_outbox]
        assert recipients.count(creator["email"].lower()) == 1

    assert_state("pending", original_title)
    assert_creator_notified_once()

    showcase_outbox.clear()
    form = _showcase_form(app, moderator, edit_url)
    form.fields["approval_status"] = "rejected"
    _submit_showcase_form(app, moderator, edit_url, form)
    assert_state("rejected", original_title)
    assert_creator_notified_once()

    form = _showcase_form(app, creator, edit_url)
    assert "approval_status" not in form.fields
    form.fields["title"] = revised_title
    _submit_showcase_form(app, creator, edit_url, form)
    assert_state("pending", revised_title)

    showcase_outbox.clear()
    form = _showcase_form(app, moderator, edit_url)
    form.fields["approval_status"] = "approved"
    _submit_showcase_form(app, moderator, edit_url, form)
    assert_state("approved", revised_title)
    assert_creator_notified_once()
    assert revised_title in app.get(read_url, status=200, follow_redirects=False).body


@pytest.mark.usefixtures("portal_ui", "clean_index")
@pytest.mark.parametrize("role", ["showcase_admin", "sysadmin"])
def test_moderator_can_approve_own_submission(app, role):
    if role == "sysadmin":
        creator = factories.Sysadmin()
    else:
        creator = factories.User()
        helpers.call_action("ckanext_showcase_admin_add", username=creator["name"])
    record = tk.get_action("ckanext_showcase_create")(
        {"user": creator["name"]}, {"title": "Moderator submission"},
    )
    stored = model.Package.get(record["id"])
    assert stored.creator_user_id == creator["id"]
    assert stored.extras["approval_status"] == "pending"

    edit_url = url_for("showcase_blueprint.edit", id=record["name"])
    form = _showcase_form(app, creator, edit_url)
    assert form.fields["approval_status"] == "pending"
    form.fields["approval_status"] = "approved"
    _submit_showcase_form(app, creator, edit_url, form)
    model.Session.expire_all()
    assert model.Package.get(record["id"]).extras["approval_status"] == "approved"


@pytest.mark.ckan_config("ckan.plugins", "showcase")
@pytest.mark.usefixtures("with_plugins", "clean_db", "clean_index")
def test_moderation_guard_and_caller_context(showcase_outbox):
    from unittest.mock import patch

    creator = factories.User()
    reviewer = factories.User()
    other = factories.User()
    helpers.call_action("ckanext_showcase_admin_add", username=reviewer["name"])
    record = factories.Dataset(type="showcase", user=creator, approval_status="pending")
    original_title = record["title"]

    def saved():
        return helpers.call_action("ckanext_showcase_show", id=record["id"])

    def actor(user):
        return {"user": user["name"], "model": model, "session": model.Session, "__auth_audit": []}

    for original_flag in (None, False, True):
        caller = actor(creator)
        if original_flag is not None:
            caller["ignore_auth"] = original_flag
        before = caller.copy()
        with patch.object(update.uploader, "get_uploader") as uploader:
            with pytest.raises(tk.NotAuthorized):
                tk.get_action("ckanext_showcase_update")(caller, {
                    "id": record["id"], "approval_status": "approved", "title": "Denied edit",
                })
            uploader.assert_not_called()
        assert caller == before
        assert caller["__auth_audit"] == []
        assert saved()["title"] == original_title
        assert saved()["approval_status"] == "pending"
        assert not showcase_outbox

    with pytest.raises(tk.ValidationError):
        tk.get_action("ckanext_showcase_update")(caller, {"id": record["id"], "approval_status": ""})
    assert caller["__auth_audit"] == []
    with pytest.raises(tk.NotAuthorized):
        update.showcase_update(actor(other), {"id": record["id"], "title": "Other user"})

    moderator = actor(reviewer)
    before = moderator.copy()
    update.showcase_update(moderator, {"id": record["id"], "approval_status": "rejected"})
    assert moderator == before
    assert saved()["approval_status"] == "rejected"
    caller = actor(creator)
    before = caller.copy()
    update.showcase_update(caller, {"id": record["id"], "title": "Resubmitted"})
    assert caller == before
    assert saved()["approval_status"] == "pending"

    showcase_outbox.clear()
    update.showcase_update(moderator, {"id": record["id"], "approval_status": "approved"})
    assert [message["recipient_email"] for message in showcase_outbox] == [creator["email"].lower()]
    update.showcase_update(moderator, {"id": record["id"], "title": "Moderator edit"})
    assert saved()["approval_status"] == "approved"
    with pytest.raises(tk.NotAuthorized):
        update.showcase_update(caller, {"id": record["id"], "title": "Late creator edit"})
    assert saved()["title"] == "Moderator edit"
    assert caller == before

    sysadmin = factories.Sysadmin()
    sysadmin_context = actor(sysadmin)
    before = sysadmin_context.copy()
    update.showcase_update(sysadmin_context, {"id": record["id"], "approval_status": "rejected"})
    assert saved()["approval_status"] == "rejected"
    assert sysadmin_context == before


@pytest.mark.ckan_config("ckan.plugins", "showcase")
@pytest.mark.usefixtures("with_plugins", "clean_db", "clean_index")
def test_package_writes_respect_showcase_moderation():
    editor = factories.User()
    org = factories.Organization(users=[{"name": editor["name"], "capacity": "editor"}])
    record = factories.Dataset(
        type="showcase", user=editor, approval_status="pending"
    )

    def save(action, record_id, **changes):
        return tk.get_action(action)({"user": editor["name"]}, {"id": record_id, **changes})

    def assert_still_pending():
        saved = helpers.call_action("ckanext_showcase_show", id=record["id"])
        assert saved["approval_status"] == "pending"

    for action in ("package_update", "package_patch"):
        for status in ("approved", "rejected"):
            with pytest.raises(tk.NotAuthorized):
                save(action, record["id"], approval_status=status)
            assert_still_pending()

        with pytest.raises(tk.ValidationError) as error:
            save(action, record["id"], extras=[{"key": "approval_status", "value": "approved"}])
        assert error.value.error_dict == {
            "extras": [{"key": ["There is a schema field with the same name"]}]
        }
        assert_still_pending()

    with pytest.raises(tk.NotAuthorized):
        tk.get_action("package_revise")({"user": editor["name"]}, {
            "match": {"id": record["id"]}, "update": {"approval_status": "approved"},
        })
    assert_still_pending()

    save("package_patch", record["id"], title="Allowed edit")
    assert helpers.call_action("ckanext_showcase_show", id=record["id"])["title"] == "Allowed edit"
    dataset = factories.Dataset(user=editor, owner_org=org["id"])
    save("package_patch", dataset["id"], title="Ordinary dataset")
    assert helpers.call_action("package_show", id=dataset["id"])["title"] == "Ordinary dataset"


@pytest.mark.ckan_config("ckan.plugins", "showcase")
@pytest.mark.usefixtures("with_plugins", "clean_db", "clean_index")
def test_submission_starts_pending_and_preserves_create_context():
    from ckanext.showcase.logic.action.create import showcase_create

    creator = factories.User()
    caller = {"user": creator["name"], "return_id_only": True}
    before = caller.copy()

    identifier = showcase_create(caller, {"title": "Submitted", "approval_status": "approved"})
    assert caller == before
    assert isinstance(identifier, str)
    saved = helpers.call_action("ckanext_showcase_show", id=identifier)
    assert saved["approval_status"] == "pending"
    assert saved["creator_user_id"] == creator["id"]

    # Simulate a Showcase created before the approval-status extra existed.
    del model.Package.get(identifier).extras["approval_status"]
    model.Session.commit()
    update.showcase_update(caller, {"id": identifier, "title": "Edited legacy submission"})
    assert helpers.call_action("ckanext_showcase_show", id=identifier)["approval_status"] == "pending"
    assert caller == before
