from unittest.mock import patch

import pytest

from ckan import model
from ckan.tests import factories, helpers
from ckanext.activity.model import Activity


pytestmark = [
    pytest.mark.ckan_config("ckan.plugins", "dsaudit activity datastore"),
    pytest.mark.usefixtures("with_plugins", "clean_index", "with_request_context"),
]


@pytest.fixture
def clean_db(reset_db, migrate_db_for):
    reset_db()
    with patch("logging.config.fileConfig"):
        migrate_db_for("activity")


def test_datastore_audit_records_real_changes_only(clean_db):
    actor = factories.Sysadmin()
    resource = factories.Resource(url_type="datastore")
    resource_id = resource["id"]
    events = model.Session.query(Activity).filter_by(object_id=resource["package_id"])

    def call(action, **data):
        return helpers.call_action(
            action, context={"user": actor["name"]}, resource_id=resource_id, **data
        )

    call("datastore_create", fields=[{"id": "city", "type": "text"}])
    try:
        created = events.filter_by(activity_type="created datastore").one()
        assert created.user_id == actor["id"]
        assert created.data["resource_id"] == resource_id

        changes = events.filter_by(activity_type="changed datastore")
        call("datastore_upsert", method="insert", records=[{"city": "Patras"}], dry_run=True)
        assert changes.count() == 0

        call("datastore_upsert", method="insert", records=[{"city": "Athens"}])
        change = changes.one()
        assert change.user_id == actor["id"]
        assert change.data["resource_id"] == resource_id
        assert change.data["records"] == [{"city": "Athens"}]
    finally:
        call("datastore_delete")

    deleted = events.filter_by(activity_type="deleted datastore").one()
    assert deleted.user_id == actor["id"]
    assert deleted.data["resource_id"] == resource_id
