"""Update policy for a previously harvested dataset after an organization transfer.

The only SQL table is the local harvest history in an in-memory SQLite database.
CKAN actions are doubles. Stop at the first requested dataset write.
"""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from ckan import model, plugins
from ckan.plugins import toolkit
from ckanext.dcat.harvesters._json import DCATJSONHarvester
from ckanext.dcat.harvesters.rdf import DCATRDFHarvester
from ckanext.harvest.harvesters import CKANHarvester
from ckanext.harvest.harvesters import base as harvest_base
from ckanext.harvest.model import HarvestObject

from ckanext.data_gov_gr.harvesters.apd_kritis_harvester import ApdKritisHarvester
from ckanext.data_gov_gr.harvesters.attica_harvester import AtticaOpenDataHarvester
from ckanext.data_gov_gr.harvesters.bank_of_greece_harvester import BankOfGreeceHarvester
from ckanext.data_gov_gr.harvesters.core_ckan_harvester import CoreCkanHarvester
from ckanext.data_gov_gr.harvesters.custom_dcat_harvester import CustomDcatHarvester
from ckanext.data_gov_gr.harvesters.dkan_ckan_harvester import DkanCkanHarvester
from ckanext.data_gov_gr.harvesters.ekan_dcat_harvester import EkanDcatHarvester
from ckanext.data_gov_gr.harvesters.oai_pmh_dcat_harvester import OaiPmhDcatHarvester
from ckanext.data_gov_gr.harvesters.pod_datajson_harvester import PodDataJsonHarvester
from ckanext.data_gov_gr.harvesters.wms_harvester import WmsCapabilitiesHarvester


class UpdateRequested(BaseException):
    """Leave the unit under test before persistence, including broad except blocks."""


@pytest.fixture(params=["source-org", "new-org"], ids=["same-owner", "transferred"])
def transfer(request, monkeypatch):
    source = SimpleNamespace(id="source-id", owner_org="source-org", config="{}")
    incoming = dict(id="dataset-id", name="dataset-name", owner_org=source.owner_org,
                    title="Dataset", resources=[])
    stored = dict(incoming, owner_org=request.param)
    obj = SimpleNamespace(id="next", guid="stable-guid", package_id=stored["id"],
                          source=source, harvest_source_id=source.id, current=False,
                          job=SimpleNamespace(source=source), add=Mock(), save=Mock(),
                          extras=[SimpleNamespace(key="status", value="change")],
                          content=json.dumps(incoming))
    engine = create_engine("sqlite://")
    HarvestObject.__table__.create(engine)
    with Session(engine) as session:
        session.execute(HarvestObject.__table__.insert().values(
            id="previous", guid=obj.guid, current=True,
            harvest_source_id=source.id, package_id=stored["id"],
        ))
        session.commit()
        monkeypatch.setattr(model, "Session", session)
        monkeypatch.setattr(harvest_base, "Session", session)
        monkeypatch.setattr(HarvestObject, "add", lambda self: session.add(self))

        def lookup(identifier):
            if identifier == source.id:
                return vars(source).copy()
            if identifier in (stored["id"], stored["name"]):
                return deepcopy(stored)
            pytest.fail(f"Unexpected package lookup: {identifier}")

        def get_package(identifier, for_update=False):
            return SimpleNamespace(type="dataset", state="active", **lookup(identifier))

        monkeypatch.setattr(model.Package, "get", get_package)

        def update(context, data):
            if data["id"] != stored["id"]:
                pytest.fail("Update requested for an unexpected dataset")
            raise UpdateRequested()

        actions = {
            "get_site_user": lambda context, data: {"name": "test-worker"},
            "package_show": lambda context, data: lookup(data["id"]),
            "package_update": update,
        }

        def get_action(name):
            if name not in actions:
                pytest.fail(f"Unexpected CKAN action: {name}")
            return actions[name]

        monkeypatch.setattr(toolkit, "get_action", get_action)
        yield SimpleNamespace(obj=obj, incoming=incoming, stored=stored,
                              allowed=stored["owner_org"] == source.owner_org)
    engine.dispose()


def check_update(transfer, operation):
    try:
        result = operation()
    except UpdateRequested:
        attempted = True
    except toolkit.NotAuthorized:
        attempted = False
    else:
        assert not result, "The import reported success without requesting an update"
        attempted = False
    if transfer.allowed:
        assert attempted, "Same-organization update never reached the write boundary"
    else:
        assert not attempted, "Update requested after the dataset moved to a different organization"


def new_harvester(cls, monkeypatch):
    harvester = object.__new__(cls)
    monkeypatch.setattr(harvester, "_get_user_name", lambda: "test-worker")

    def record_error(message, obj, stage):
        # An unrelated parsing, plugin, or mock failure must not look like a denial.
        if not any(word in message.lower() for word in ("organi", "owner")):
            pytest.fail(f"Unexpected import error: {message}")

    monkeypatch.setattr(harvester, "_save_object_error", record_error)
    return harvester


@pytest.mark.parametrize("cls", [
    CKANHarvester, CoreCkanHarvester, DkanCkanHarvester,
    AtticaOpenDataHarvester, WmsCapabilitiesHarvester,
])
def test_ckan_update_after_transfer(cls, transfer, monkeypatch):
    harvester = new_harvester(cls, monkeypatch)
    # CKAN's import_stage explicitly selects the modern package_show format.
    options = {} if cls is WmsCapabilitiesHarvester else {"package_dict_form": "package_show"}
    check_update(transfer, lambda: harvester._create_or_update_package(
        transfer.incoming, transfer.obj, **options))


@pytest.mark.parametrize("cls", [
    DCATRDFHarvester, DCATJSONHarvester, CustomDcatHarvester, ApdKritisHarvester,
    BankOfGreeceHarvester, EkanDcatHarvester, OaiPmhDcatHarvester, PodDataJsonHarvester,
])
def test_dcat_update_after_transfer(cls, transfer, monkeypatch):
    from ckan.lib import plugins as lib_plugins

    harvester = new_harvester(cls, monkeypatch)
    monkeypatch.setattr(harvester, "_read_datasets_from_db", lambda guid: [(transfer.stored["id"],)])
    monkeypatch.setattr(harvester, "modify_package_dict", lambda data, *args: data)
    monkeypatch.setattr(plugins, "PluginImplementations", lambda interface: ())
    monkeypatch.setattr(lib_plugins, "lookup_package_plugin", lambda name: Mock())
    if cls is DCATJSONHarvester:
        monkeypatch.setattr(harvester, "_get_package_dict", lambda obj: (transfer.incoming, {}))
    check_update(transfer, lambda: harvester.import_stage(transfer.obj))


@pytest.mark.parametrize("kind", ["documents", "maps"])
def test_geonode_update_after_transfer(kind, transfer, monkeypatch):
    # GeoNode and spatial are optional extensions in a standalone data-gov-gr install.
    module = pytest.importorskip(f"ckanext.geonode_harvest.harvesters.{kind}")
    cls = getattr(module, f"Geonode{kind.title()}Harvester")
    harvester = new_harvester(cls, monkeypatch)
    check_update(transfer, lambda: harvester._upsert_package(transfer.incoming, transfer.obj))


def test_csw_update_after_transfer(transfer, monkeypatch):
    csw = pytest.importorskip("ckanext.spatial.harvesters.csw")
    from ckanext.spatial.harvesters import base as spatial_base

    harvester = new_harvester(csw.CSWHarvester, monkeypatch)
    metadata = {"guid": transfer.obj.guid, "metadata-date": "2026-01-01"}
    parser = Mock()
    parser.read_values.return_value = metadata
    monkeypatch.setattr(spatial_base, "ISODocument", lambda content: parser)
    monkeypatch.setattr(harvester, "_validate_document", lambda *args: (True, None, []))
    monkeypatch.setattr(harvester, "get_package_dict", lambda *args: transfer.incoming)
    monkeypatch.setattr(plugins, "PluginImplementations", lambda interface: ())
    check_update(transfer, lambda: harvester.import_stage(transfer.obj))


@pytest.mark.parametrize("kind", ["documents", "maps"])
def test_geonode_source_mismatch_fails_only_the_object(kind, monkeypatch):
    module = pytest.importorskip(f"ckanext.geonode_harvest.harvesters.{kind}")
    cls = getattr(module, f"Geonode{kind.title()}Harvester")
    harvester = object.__new__(cls)
    source = SimpleNamespace(id="source", config="{}", url="https://example.test/")
    obj = SimpleNamespace(content='{"pk": 1}', guid="geo", source=source,
                          harvest_source_id="other", job=SimpleNamespace(source=source))
    error = Mock()
    monkeypatch.setattr(harvester, "_save_object_error", error)
    monkeypatch.setattr(model, "Session", Mock())
    assert harvester.import_stage(obj) is False
    model.Session.rollback.assert_called_once_with()
    error.assert_called_once_with("Harvest object and job sources disagree", obj, "Import")


@pytest.mark.parametrize("cls", [
    CoreCkanHarvester, DkanCkanHarvester, WmsCapabilitiesHarvester, AtticaOpenDataHarvester,
])
@pytest.mark.parametrize("existing", [False, True])
def test_owner_override_is_rejected_before_write(cls, existing, monkeypatch):
    harvester = new_harvester(cls, monkeypatch)
    obj = SimpleNamespace(guid="guid", source=SimpleNamespace(config="{}"))
    monkeypatch.setattr(harvester, "_source_owner_org", lambda obj: "source-org")
    monkeypatch.setattr(harvester, "_save_object_error", Mock())
    monkeypatch.setattr(toolkit, "get_action", lambda name: pytest.fail(f"Unexpected write {name}"))

    def lookup(data, obj):
        if not existing:
            raise toolkit.ObjectNotFound()
        return dict(id="owned", name="owned", owner_org="source-org")

    monkeypatch.setattr(harvester, "_find_existing_package", lookup)
    data = dict(id="incoming", name="dataset", owner_org="other-org")
    assert not harvester._create_or_update_package(data, obj)
    assert "organization denied" in harvester._save_object_error.call_args.args[0]
