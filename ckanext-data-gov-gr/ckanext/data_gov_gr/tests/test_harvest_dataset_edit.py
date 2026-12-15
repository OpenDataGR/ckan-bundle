from unittest.mock import patch

import pytest

from ckan import model
from ckan.tests import factories, helpers


pytestmark = [
    pytest.mark.ckan_config("ckan.plugins", "activity data_gov_gr"),
    pytest.mark.usefixtures("activity_tables"),
]


@pytest.fixture
def activity_tables(with_plugins, clean_db, migrate_db_for):
    # The activity migration reconfigures logging and disables other tests' loggers.
    with patch("logging.config.fileConfig"):
        migrate_db_for("activity")


@pytest.mark.parametrize("metadata", [
    {
        "guid": "https://example.org/dataset/alpha",
        "uri": "https://example.org/dataset/alpha",
        "identifier": "alpha",
        "modified": "2026-12-01T10:00:00",
    },
    {"guid": "source-layer", "wms_layer_name": "example:layer"},
    {"identifier": "manually-entered"},
], ids=["dcat", "wms", "manual"])
def test_dataset_edit_keeps_harvest_metadata(app, metadata):
    dataset = factories.Dataset(extras=[
        {"key": key, "value": value} for key, value in metadata.items()
    ] + [{"key": "obsolete", "value": "remove me"}])

    # As in a scheming edit, the submitted extras omit the harvester fields.
    app.post(
        "/dataset/edit/" + dataset["name"],
        headers={"Authorization": factories.SysadminWithToken()["token"]},
        data={
            "_ckan_phase": "dataset_new_1",
            "save": "",
            "name": dataset["name"],
            "title": "Edited in the UI",
            "extras__0__key": "custom",
            "extras__0__value": "edited",
        },
        follow_redirects=False,
        status=302,
    )

    stored = model.Package.get(dataset["id"])
    assert stored.title == "Edited in the UI"
    expected = {"custom": "edited"}
    if "guid" in metadata:
        expected.update(metadata)
    assert dict(stored.extras) == expected


def test_package_update_can_replace_harvest_metadata():
    dataset = factories.Dataset(extras=[
        {"key": "guid", "value": "old"},
        {"key": "identifier", "value": "alpha"},
    ])
    helpers.call_action(
        "package_update", context={"user": factories.Sysadmin()["name"]},
        id=dataset["id"], name=dataset["name"],
        title=dataset["title"], extras=[{"key": "guid", "value": "new"}],
    )
    model.Session.remove()
    assert dict(model.Package.get(dataset["id"]).extras) == {"guid": "new"}
