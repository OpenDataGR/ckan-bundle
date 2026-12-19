from types import SimpleNamespace

import pytest

from ckanext.dcat.harvesters.base import DCATHarvester
from ckanext.dcat.harvesters.rdf import DCATRDFHarvester
from ckanext.harvest.harvesters.base import HarvestPackageOwnershipError
from ckanext.data_gov_gr.harvesters.apd_kritis_harvester import (
    ApdKritisHarvester,
)
from ckanext.data_gov_gr.harvesters.bank_of_greece_harvester import (
    BankOfGreeceHarvester,
)
from ckanext.data_gov_gr.harvesters.custom_dcat_harvester import (
    CustomDcatHarvester,
)
from ckanext.data_gov_gr.harvesters.ekan_dcat_harvester import (
    EkanDcatHarvester,
)
from ckanext.data_gov_gr.harvesters.oai_pmh_dcat_harvester import (
    OaiPmhDcatHarvester,
)
from ckanext.data_gov_gr.harvesters.pod_datajson_harvester import (
    PodDataJsonHarvester,
)


DCAT_FAMILY = (
    CustomDcatHarvester,
    BankOfGreeceHarvester,
    EkanDcatHarvester,
    OaiPmhDcatHarvester,
    PodDataJsonHarvester,
    ApdKritisHarvester,
)


def _new_harvester(harvester_class):
    # Bypass SingletonPlugin state so parametrized cases stay independent.
    return object.__new__(harvester_class)


def _harvest_object():
    return SimpleNamespace(
        id="object-a",
        guid="remote-guid",
        harvest_source_id="source-a",
        source=SimpleNamespace(id="source-a"),
    )


@pytest.mark.parametrize("harvester_class", DCAT_FAMILY)
def test_dcat_family_uses_the_guarded_rdf_import_flow(harvester_class):
    assert issubclass(harvester_class, DCATRDFHarvester)
    assert harvester_class.import_stage is DCATRDFHarvester.import_stage
    assert (
        harvester_class._get_source_owned_existing_dataset
        is DCATHarvester._get_source_owned_existing_dataset
    )


@pytest.mark.parametrize("harvester_class", DCAT_FAMILY)
def test_dcat_family_resolves_only_same_source_history(
    monkeypatch, harvester_class
):
    harvester = _new_harvester(harvester_class)
    harvest_object = _harvest_object()
    trusted = {
        "id": "trusted-local-id",
        "name": "trusted-local-name",
        "owner_org": "org-a",
    }
    monkeypatch.setattr(
        harvester, "_find_existing_package", lambda package, obj: trusted)
    monkeypatch.setattr(harvester, "_source_owner_org", lambda obj: "org-a")

    assert harvester._get_source_owned_existing_dataset(
        harvest_object) == trusted


@pytest.mark.parametrize("harvester_class", DCAT_FAMILY)
def test_dcat_family_rejects_global_guid_collision(
    monkeypatch, harvester_class
):
    harvester = _new_harvester(harvester_class)
    harvest_object = _harvest_object()

    def no_same_source_history(package, obj):
        from ckan import plugins as p

        raise p.toolkit.ObjectNotFound()

    monkeypatch.setattr(
        harvester, "_find_existing_package", no_same_source_history)
    monkeypatch.setattr(
        harvester,
        "_read_datasets_from_db",
        lambda guid: [("foreign-package",)],
    )

    with pytest.raises(HarvestPackageOwnershipError, match="GUID collision"):
        harvester._get_source_owned_existing_dataset(harvest_object)
