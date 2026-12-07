import pytest
from bs4 import BeautifulSoup

from ckan.tests import factories, helpers
from ckanext.showcase.logic import auth


@pytest.mark.ckan_config("ckan.plugins", "showcase")
@pytest.mark.usefixtures("with_plugins", "clean_db", "clean_index")
def test_approval_control_in_pending_showcase_edit_form(app):
    creator = factories.User()
    moderator = factories.User()
    helpers.call_action("ckanext_showcase_admin_add", username=moderator["name"])
    showcase = factories.Dataset(
        type="showcase", user=creator, approval_status="pending"
    )

    for user, can_approve in [(creator, False), (moderator, True)]:
        page = app.get(
            "/showcase/edit/" + showcase["name"],
            status=200,
            extra_environ={"REMOTE_USER": user["name"]},
        )
        form = BeautifulSoup(page.body, "html.parser").select_one("form#dataset-edit")
        assert form is not None
        assert form.select_one('[name="title"]') is not None
        control = form.select_one('[name="approval_status"]')
        if can_approve:
            assert control is not None and not control.has_attr("disabled")
            assert control.select_one('option[value="approved"]') is not None
        else:
            assert control is None


@pytest.mark.parametrize(
    ("actor", "changes", "expected"),
    [
        pytest.param("creator", {"title": "New title"}, True, id="creator-edit"),
        pytest.param("creator", {"approval_status": "approved"}, False, id="creator-approval"),
        pytest.param("moderator", {"approval_status": "approved"}, True, id="moderator-approval"),
    ],
)
def test_update_authorization_for_pending_showcase(monkeypatch, actor, changes, expected):
    """Exercise the permission decision in memory, without performing an update."""
    pending = {"id": "example", "creator_user_id": "creator", "approval_status": "pending"}
    monkeypatch.setattr(auth.moderation, "stored_showcase", lambda reference: pending.copy())
    monkeypatch.setattr(auth, "_get_logged_user_id", lambda context: context["user"])
    monkeypatch.setattr(auth, "_is_showcase_admin", lambda context: context["user"] == "moderator")

    decision = auth.update({"user": actor}, {"id": pending["id"], **changes})

    assert decision["success"] is expected


@pytest.mark.parametrize("data", [
    {"approval_status": "unknown"},
    {"extras": None},
    {"extras": [None]},
    {"approval_status": "approved", "extras": [{"key": "approval_status", "value": "pending"}]},
    {"extras": [{"key": "approval_status", "deleted": True}]},
])
def test_invalid_approval_metadata_is_rejected(data):
    from ckan.plugins.toolkit import ValidationError

    with pytest.raises(ValidationError):
        auth.moderation.approval_fields(data)
