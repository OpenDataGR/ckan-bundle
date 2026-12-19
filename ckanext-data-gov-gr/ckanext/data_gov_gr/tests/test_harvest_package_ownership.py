from types import SimpleNamespace
from unittest.mock import Mock

import ckanext.data_gov_gr.harvesters.wms_harvester as wms_harvester
from ckanext.data_gov_gr.harvesters.wms_harvester import (
    WmsCapabilitiesHarvester,
)


def test_wms_update_uses_source_owned_package_id(monkeypatch):
    harvester = WmsCapabilitiesHarvester()
    harvest_object = SimpleNamespace(id="object-id", guid="layer-guid")
    package_dict = {"name": "remote-generated-name", "title": "Layer title"}
    updated = {}
    marked = {}

    monkeypatch.setattr(harvester, "_get_user_name", lambda: "harvest")
    monkeypatch.setattr(harvester, "_lock_package", lambda id: SimpleNamespace(
        id=id, owner_org="source-org", state="active"))
    monkeypatch.setattr(harvester, "_source_owner_org", lambda obj: "source-org")
    monkeypatch.setattr(
        harvester,
        "_find_existing_package",
        lambda package, obj: {"id": "trusted-local-id", "name": "local-name"},
    )
    monkeypatch.setattr(
        harvester,
        "_mark_harvest_object_current",
        lambda obj, package_id, **kwargs: marked.update(package_id=package_id),
    )
    monkeypatch.setattr(
        wms_harvester,
        "Session",
        SimpleNamespace(commit=Mock()),
    )

    def get_action(action):
        assert action == "package_update"

        def package_update(context, data_dict):
            updated.update(context=context, data=dict(data_dict))
            return {"id": data_dict["id"]}

        return package_update

    monkeypatch.setattr(wms_harvester.toolkit, "get_action", get_action)

    assert harvester._create_or_update_package(
        package_dict, harvest_object) is True
    assert updated["data"]["id"] == "trusted-local-id"
    assert marked["package_id"] == "trusted-local-id"


def test_wms_new_layer_uses_create_without_update_fallback(monkeypatch):
    harvester = WmsCapabilitiesHarvester()
    harvest_object = SimpleNamespace(id="object-id", guid="new-layer-guid")
    package_dict = {"name": "new-layer", "title": "New layer"}
    called_actions = []
    marked = {}

    monkeypatch.setattr(harvester, "_get_user_name", lambda: "harvest")
    monkeypatch.setattr(harvester, "_source_owner_org", lambda obj: "source-org")

    def no_existing_package(package, obj):
        raise wms_harvester.toolkit.ObjectNotFound()

    monkeypatch.setattr(
        harvester, "_find_existing_package", no_existing_package)
    monkeypatch.setattr(
        harvester,
        "_mark_harvest_object_current",
        lambda obj, package_id, **kwargs: marked.update(package_id=package_id),
    )
    monkeypatch.setattr(
        wms_harvester,
        "Session",
        SimpleNamespace(commit=Mock()),
    )

    def get_action(action):
        called_actions.append(action)
        assert action == "package_create"
        return lambda context, data_dict: {"id": "new-local-id"}

    monkeypatch.setattr(wms_harvester.toolkit, "get_action", get_action)

    assert harvester._create_or_update_package(
        package_dict, harvest_object) is True
    assert called_actions == ["package_create"]
    assert "id" not in package_dict
    assert marked["package_id"] == "new-local-id"
