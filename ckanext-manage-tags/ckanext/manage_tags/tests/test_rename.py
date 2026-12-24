from unittest.mock import patch

import pytest

import ckan.model as model
import ckan.plugins.toolkit as tk
from ckan.tests import factories
from ckanext.manage_tags import jobs


pytestmark = [
    pytest.mark.ckan_config("ckan.plugins", "manage_tags"),
    pytest.mark.usefixtures("with_plugins", "clean_db", "clean_index"),
]


@pytest.mark.parametrize("reindex", [False, True])
def test_rename_tag_reindexes_only_affected_datasets_when_requested(reindex):
    admin = factories.Sysadmin()
    dataset = factories.Dataset(tags=[{"name": "old-tag"}])
    factories.Dataset(tags=[{"name": "unrelated-tag"}])
    tag_id = model.Tag.by_name("old-tag").id

    with patch("ckanext.manage_tags.actions.bg_jobs.enqueue") as enqueue:
        enqueue.return_value.id = "test-job"
        result = tk.get_action("manage_tags_tag_update")(
            {"user": admin["name"]},
            {"id": tag_id, "name": "new-tag", "reindex": reindex},
        )

    assert model.Tag.by_id(tag_id).name == "new-tag"
    assert [p["id"] for p in result["affected_packages"]] == [dataset["id"]]
    if reindex:
        enqueue.assert_called_once()
        assert enqueue.call_args.args[0] is jobs.reindex_packages_for_tag_rename
        assert enqueue.call_args.kwargs["kwargs"] == {
            "package_ids": [dataset["id"]],
            "old_name": "old-tag",
            "new_name": "new-tag",
        }
        assert result["reindex_job_id"] == "test-job"
    else:
        enqueue.assert_not_called()
        assert result["reindex_job_id"] is None
