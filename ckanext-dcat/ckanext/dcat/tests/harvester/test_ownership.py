import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest

from ckan import plugins as p
from ckanext.harvest.harvesters.base import HarvestPackageOwnershipError

from ckanext.dcat.harvesters._json import DCATJSONHarvester
from ckanext.dcat.harvesters import _json as json_harvester_module
from ckanext.dcat.harvesters.base import DCATHarvester
from ckanext.dcat.harvesters.rdf import DCATRDFHarvester
from ckanext.dcat.harvesters import rdf as rdf_harvester_module


def _harvest_object(guid="remote-guid", source_id="source-a", **kwargs):
    values = {
        "id": "object-new",
        "guid": guid,
        "harvest_source_id": source_id,
        "source": SimpleNamespace(id=source_id),
        "extras": [],
        "add": Mock(),
        "content": json.dumps({
            "name": "remote-dataset",
            "title": "Remote dataset",
            "resources": [],
        }),
    }
    values.update(kwargs)
    return SimpleNamespace(**values)


def _new_harvester(harvester_class):
    # Harvester plugins inherit SingletonPlugin. Bypass its shared singleton
    # cache so every unit test gets an instance of the requested subclass.
    return object.__new__(harvester_class)


def _prepare_import_flow(
    monkeypatch, harvester_class, package_dict, existing_dataset
):
    """Run import_stage with CKAN actions captured but no database writes."""
    harvester = _new_harvester(harvester_class)
    harvest_object = _harvest_object(content=json.dumps(package_dict))
    calls = []
    marked = []
    session = SimpleNamespace(
        commit=Mock(), rollback=Mock(), execute=Mock(), flush=Mock())

    monkeypatch.setattr(harvester, "_get_user_name", lambda: "harvest")
    monkeypatch.setattr(harvester, "_source_owner_org", lambda obj: "org-a")
    monkeypatch.setattr(harvester, "_lock_package", lambda id: SimpleNamespace(
        id=id, owner_org="org-a", state="active"))
    monkeypatch.setattr(
        harvester,
        "_get_source_owned_existing_dataset",
        lambda obj: existing_dataset,
    )
    def mark_current(obj, package_id):
        obj.current = True
        obj.package_id = package_id
        marked.append(package_id)

    monkeypatch.setattr(harvester, "_mark_harvest_object_current", mark_current)

    def get_action(action):
        def captured_action(context, data_dict):
            if harvester_class is DCATJSONHarvester and action == 'package_update':
                assert 'schema' not in context
            calls.append((action, dict(data_dict)))
            return data_dict.get("id")

        return captured_action

    monkeypatch.setattr(rdf_harvester_module.model, "Session", session)
    monkeypatch.setattr(rdf_harvester_module.p.toolkit, "get_action", get_action)

    if harvester_class is DCATRDFHarvester:
        package_plugin = SimpleNamespace(
            create_package_schema=lambda: {},
            update_package_schema=lambda: {},
        )
        monkeypatch.setattr(
            rdf_harvester_module.lib_plugins,
            "lookup_package_plugin",
            lambda package_type: package_plugin,
        )
        monkeypatch.setattr(
            rdf_harvester_module.p, "PluginImplementations", lambda interface: [])
    else:
        monkeypatch.setattr(
            harvester,
            "_get_package_dict",
            lambda obj: (json.loads(obj.content), {}),
        )
        monkeypatch.setattr(
            json_harvester_module.logic.schema,
            "default_create_package_schema",
            lambda: {},
        )
        monkeypatch.setattr(
            json_harvester_module.logic.schema,
            "default_update_package_schema",
            lambda: {},
        )

    return harvester, harvest_object, calls, marked, session


def test_first_import_without_history_has_no_update_target(monkeypatch):
    harvester = _new_harvester(DCATHarvester)
    harvest_object = _harvest_object()

    def not_found(package_dict, obj):
        raise p.toolkit.ObjectNotFound()

    monkeypatch.setattr(harvester, "_find_existing_package", not_found)
    monkeypatch.setattr(
        harvester, "_read_datasets_from_db", lambda guid: [])

    assert harvester._get_source_owned_existing_dataset(harvest_object) is None


def test_same_source_history_returns_trusted_package(monkeypatch):
    harvester = _new_harvester(DCATHarvester)
    harvest_object = _harvest_object()
    trusted = {
        "id": "package-a",
        "name": "trusted-package",
        "owner_org": "org-a",
    }

    monkeypatch.setattr(harvester, "_source_package_id", lambda obj: trusted["id"])
    monkeypatch.setattr(harvester, "_package_show_by_id", lambda id: trusted)
    monkeypatch.setattr(harvester, "_source_owner_org", lambda obj: "org-a")

    assert harvester._get_source_owned_existing_dataset(harvest_object) == trusted


def test_cross_organization_mapping_is_denied(monkeypatch):
    harvester = _new_harvester(DCATHarvester)
    harvest_object = _harvest_object()
    trusted = {
        "id": "package-a",
        "name": "trusted-package",
        "owner_org": "org-b",
    }

    monkeypatch.setattr(harvester, "_source_package_id", lambda obj: trusted["id"])
    monkeypatch.setattr(harvester, "_package_show_by_id", lambda id: trusted)
    monkeypatch.setattr(harvester, "_source_owner_org", lambda obj: "org-a")

    with pytest.raises(HarvestPackageOwnershipError, match="Cross-organization"):
        harvester._get_source_owned_existing_dataset(harvest_object)


def test_remote_owner_organization_is_denied(monkeypatch):
    harvester = _new_harvester(DCATHarvester)
    harvest_object = _harvest_object()
    monkeypatch.setattr(harvester, "_source_owner_org", lambda obj: "org-a")

    with pytest.raises(
        HarvestPackageOwnershipError,
        match="Remote harvested package organization denied",
    ):
        harvester._bind_dataset_owner_to_source(
            harvest_object, {"owner_org": "org-b"}
        )


def test_missing_import_owner_is_bound_to_source(monkeypatch):
    harvester = _new_harvester(DCATHarvester)
    harvest_object = _harvest_object()
    package_dict = {"name": "remote-dataset"}
    monkeypatch.setattr(harvester, "_source_owner_org", lambda obj: "org-a")

    result = harvester._bind_dataset_owner_to_source(
        harvest_object, package_dict)

    assert result["owner_org"] == "org-a"


def test_global_guid_collision_is_denied_not_selected(monkeypatch):
    harvester = _new_harvester(DCATHarvester)
    harvest_object = _harvest_object()

    def not_found(package_dict, obj):
        raise p.toolkit.ObjectNotFound()

    monkeypatch.setattr(harvester, "_find_existing_package", not_found)
    monkeypatch.setattr(
        harvester,
        "_read_datasets_from_db",
        lambda guid: [("other-package",)],
    )

    with pytest.raises(HarvestPackageOwnershipError, match="GUID collision"):
        harvester._get_source_owned_existing_dataset(harvest_object)


@pytest.mark.parametrize("harvester_class", [DCATRDFHarvester, DCATJSONHarvester])
def test_import_ownership_failure_is_limited_to_object(
    monkeypatch, harvester_class
):
    harvester = _new_harvester(harvester_class)
    harvest_object = _harvest_object()
    saved_errors = []

    if harvester_class is DCATJSONHarvester:
        monkeypatch.setattr(
            harvester,
            "_get_package_dict",
            lambda obj: (
                {
                    "name": "remote-dataset",
                    "title": "Remote dataset",
                    "resources": [],
                },
                {},
            ),
        )

    def deny(obj):
        raise HarvestPackageOwnershipError("DCAT GUID collision denied")

    monkeypatch.setattr(
        harvester, "_get_source_owned_existing_dataset", deny)
    monkeypatch.setattr(
        harvester,
        "_save_object_error",
        lambda message, obj, stage: saved_errors.append((message, obj, stage)),
    )

    assert harvester.import_stage(harvest_object) is False
    assert saved_errors == [
        ("DCAT GUID collision denied", harvest_object, "Import")
    ]


@pytest.mark.parametrize("harvester_class", [DCATRDFHarvester, DCATJSONHarvester])
def test_first_import_creates_source_owned_dataset_with_local_id(
    monkeypatch, harvester_class
):
    package_dict = {
        "id": "remote-controlled-id",
        "name": "remote-dataset",
        "title": "Remote dataset",
        "resources": [],
    }
    harvester, harvest_object, calls, marked, session = _prepare_import_flow(
        monkeypatch, harvester_class, package_dict, existing_dataset=None)

    assert harvester.import_stage(harvest_object) is True

    assert [action for action, data in calls] == ["package_create"]
    created = calls[0][1]
    assert created["id"] != "remote-controlled-id"
    assert str(UUID(created["id"])) == created["id"]
    assert created["owner_org"] == "org-a"
    assert harvest_object.package_id == created["id"]
    assert harvest_object.current is True
    assert marked == [created["id"]]
    session.commit.assert_called_once_with()


@pytest.mark.parametrize("harvester_class", [DCATRDFHarvester, DCATJSONHarvester])
def test_update_uses_trusted_dataset_and_preserves_resource_id(
    monkeypatch, harvester_class
):
    package_dict = {
        "id": "remote-controlled-id",
        "name": "remote-renamed-dataset",
        "title": "Updated title",
        "resources": [{
            "uri": "https://example.test/distribution/1",
            "url": "https://example.test/file.csv",
            "title": "CSV",
            "format": "CSV",
        }],
    }
    existing_dataset = {
        "id": "trusted-local-id",
        "name": "trusted-local-name",
        "owner_org": "org-a",
        "resources": [{
            "id": "trusted-resource-id",
            "uri": "https://example.test/distribution/1",
            "url": "https://example.test/file.csv",
            "title": "CSV",
            "format": "CSV",
        }],
    }
    harvester, harvest_object, calls, marked, session = _prepare_import_flow(
        monkeypatch, harvester_class, package_dict, existing_dataset)

    assert harvester.import_stage(harvest_object) is True

    assert [action for action, data in calls] == ["package_update"]
    updated = calls[0][1]
    assert updated["id"] == "trusted-local-id"
    assert updated["name"] == "trusted-local-name"
    assert updated["owner_org"] == "org-a"
    assert updated["resources"][0]["id"] == "trusted-resource-id"
    assert marked == ["trusted-local-id"]
    session.commit.assert_called_once_with()


@pytest.mark.parametrize("harvester_class", [DCATRDFHarvester, DCATJSONHarvester])
def test_delete_uses_only_source_owned_dataset(monkeypatch, harvester_class):
    existing_dataset = {
        "id": "trusted-local-id",
        "name": "trusted-local-name",
        "owner_org": "org-a",
        "resources": [],
    }
    harvester, harvest_object, calls, marked, session = _prepare_import_flow(
        monkeypatch, harvester_class, {}, existing_dataset)
    harvest_object.extras = [SimpleNamespace(key="status", value="delete")]

    monkeypatch.setattr(harvester, "_find_existing_package", lambda data, obj: existing_dataset)
    harvest_object.gathered = datetime.utcnow()
    current = Mock()
    current.filter_by.return_value.with_entities.return_value.one.return_value = (
        1, harvest_object.gathered - timedelta(seconds=1))
    monkeypatch.setattr(harvester, "_current_objects", lambda obj: current)

    assert harvester.import_stage(harvest_object) is True
    assert harvest_object.current is False
    current.update.assert_called_once_with({"current": False}, synchronize_session=False)
    assert calls == [("package_delete", {"id": "trusted-local-id"})]
    assert marked == []


@pytest.mark.parametrize("harvester_class", [DCATRDFHarvester, DCATJSONHarvester])
def test_cross_source_delete_failure_is_limited_to_object(
    monkeypatch, harvester_class
):
    harvester, harvest_object, calls, marked, session = _prepare_import_flow(
        monkeypatch, harvester_class, {}, existing_dataset=None)
    harvest_object.extras = [SimpleNamespace(key="status", value="delete")]
    saved_errors = []

    def deny(data, obj):
        raise HarvestPackageOwnershipError("Cross-source delete denied")

    monkeypatch.setattr(harvester, "_find_existing_package", deny)
    monkeypatch.setattr(
        harvester,
        "_save_object_error",
        lambda message, obj, stage: saved_errors.append((message, obj, stage)),
    )

    assert harvester.import_stage(harvest_object) is False
    assert calls == []
    assert marked == []
    assert saved_errors == [
        ("Cross-source delete denied", harvest_object, "Import")
    ]


@pytest.mark.parametrize("harvester_class", [DCATRDFHarvester, DCATJSONHarvester])
def test_commit_failure_is_limited_to_object(monkeypatch, harvester_class):
    harvester, obj, calls, _, session = _prepare_import_flow(
        monkeypatch, harvester_class, {"name": "new-dataset", "resources": []}, None)
    session.commit.side_effect = RuntimeError("deferred indexing failed")
    error = Mock()
    monkeypatch.setattr(harvester, "_save_object_error", error)

    assert harvester.import_stage(obj) is False
    assert calls[0][0] == "package_create"
    session.rollback.assert_called_once_with()
    error.assert_called_once()
    assert "deferred indexing failed" in error.call_args.args[0]
    assert error.call_args.args[1:] == (obj, "Import")
