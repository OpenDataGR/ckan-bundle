"""Integration tests for relationships with external datasets."""

import pytest

from ckan import model
from ckan.tests import factories, helpers


@pytest.mark.ckan_config("ckan.plugins", "relationships")
@pytest.mark.usefixtures("with_plugins", "clean_db", "clean_index")
def test_external_relationship_is_unique_and_can_be_removed():
    subject = factories.Dataset()["id"]
    uri = "https://example.invalid/data/source"
    relation = "References"

    for _ in range(2):
        helpers.call_action(
            "package_relationship_create", context={"model": model},
            subject=subject, type=relation, comment=uri,
        )

    links = helpers.call_action(
        "package_relationships_list", context={"model": model}, id=subject,
    )
    assert len(links) == 1
    assert links[0]["subject"] == subject
    assert links[0]["object"] is None
    assert links[0]["type"] == relation
    assert links[0]["comment"] == uri

    helpers.call_action(
        "package_relationship_delete_by_uri", context={"model": model},
        subject=subject, type=relation, uri=uri,
    )
    assert helpers.call_action(
        "package_relationships_list", context={"model": model}, id=subject,
    ) == []
