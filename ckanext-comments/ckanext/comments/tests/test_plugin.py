"""Integration tests for the discussion shown on a dataset page."""

import pytest

import ckan.plugins.toolkit as tk
from ckan.tests import factories


@pytest.mark.usefixtures("clean_db", "with_request_context")
@pytest.mark.ckan_config("ckanext.comments.require_approval", "true")
def test_dataset_comment_visible_to_visitors_only_after_approval():
    dataset = factories.Dataset()
    author = factories.User(fullname="Test Author")
    moderator = factories.Sysadmin()
    subject = {"subject_type": "package", "subject_id": dataset["id"]}
    content = "When will the dataset be updated?"

    comment = tk.get_action("comments_comment_create")(
        {"user": author["name"]},
        {**subject, "content": content, "create_thread": True},
    )
    assert not comment["approved"]

    # The visitor viewing the discussion is not the author or moderator.
    template = "comments/snippets/thread.html"
    before = tk.render_snippet(template, subject)
    assert dataset["id"] in before
    assert content not in before

    tk.get_action("comments_comment_approve")(
        {"user": moderator["name"]}, {"id": comment["id"]}
    )
    after = tk.render_snippet(template, subject)
    assert content in after
    assert author["fullname"] in after
