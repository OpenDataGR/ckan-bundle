"""RDF export of Data.gov.gr service references and DataStore endpoints."""

import json
from unittest.mock import ANY, Mock

import pytest
from ckan.plugins import toolkit
from rdflib import Literal, URIRef
from rdflib.namespace import RDF

from ckanext.dcat.processors import RDFSerializer
from ckanext.dcat.profiles import DCAT, DCATAP, DCT, FOAF


SITE = "https://data.gov.gr"
SERVICE = URIRef(f"{SITE}/dataset/dataset-id/resource/resource-id/access-service")
pytestmark = pytest.mark.ckan_config("ckan.site_url", SITE)


@pytest.fixture
def package_show(monkeypatch):
    """Keep CKAN's other actions available to the serializer."""
    show = Mock()
    get_action = toolkit.get_action
    monkeypatch.setattr(
        toolkit,
        "get_action",
        lambda name: show if name == "package_show" else get_action(name),
    )
    return show


@pytest.fixture(params=["euro_dcat_ap_2", "euro_dcat_ap_3"])
def serialize(request):
    def export(resource, **dataset_fields):
        dataset = {
            "id": "dataset-id",
            "name": "example",
            "title": "Example",
            "resources": [
                {"id": "resource-id", "package_id": "dataset-id", **resource}
            ],
            **dataset_fields,
        }
        serializer = RDFSerializer(profiles=[request.param])
        subject = serializer.graph_from_dataset(dataset)
        graph = serializer.g
        distribution, = graph.objects(subject, DCAT.distribution)
        return graph, set(graph.objects(distribution, DCAT.accessService))

    return export


def test_linked_service_takes_precedence_over_datastore(serialize, package_show):
    package_show.return_value = {
        "type": "data-service",
        "title": "Weather API",
        "notes": "Hourly measurements",
        "endpoint_url": ["https://example.org/hourly", "https://example.org/daily"],
    }
    graph, services = serialize({
        "datastore_active": True,
        "access_services": [{"uri": f"{SITE}/data-service/weather"}],
    })

    package_show.assert_called_once_with(ANY, {"id": "weather"})
    assert services == {SERVICE}
    assert (SERVICE, RDF.type, DCAT.DataService) in graph
    assert set(graph.objects(SERVICE, DCT.title)) == {Literal("Weather API")}
    assert set(graph.objects(SERVICE, DCT.description)) == {
        Literal("Hourly measurements")
    }
    assert set(graph.objects(SERVICE, DCAT.endpointURL)) == {
        URIRef("https://example.org/hourly"), URIRef("https://example.org/daily")
    }


def test_missing_service_keeps_original_uri(serialize, package_show):
    package_show.side_effect = toolkit.ObjectNotFound()
    uri = f"{SITE}/data-service/missing"
    graph, services = serialize({"access_services": [{"uri": uri}]})

    package_show.assert_called_once_with(ANY, {"id": "missing"})
    assert services == {URIRef(uri)}
    assert not list(graph.predicate_objects(URIRef(uri)))


def test_multiple_references_keep_distinct_service_metadata(serialize, package_show):
    records = {
        slug: {
            "type": "data-service",
            "title": slug.title(),
            "endpoint_url": [f"https://example.org/{slug}"],
        }
        for slug in ("air", "water")
    }
    package_show.side_effect = lambda context, data: records[data["id"]]
    graph, services = serialize({
        "access_services": json.dumps([
            {"uri": f"{SITE}/data-service/air"},
            {"uri": f"{SITE}/data-service/water"},
        ]),
    })

    second = URIRef(f"{SERVICE}-1")
    assert services == {SERVICE, second}
    for node, slug in [(SERVICE, "air"), (second, "water")]:
        assert set(graph.objects(node, DCT.title)) == {Literal(records[slug]["title"])}
        assert set(graph.objects(node, DCAT.endpointURL)) == {
            URIRef(f"https://example.org/{slug}")
        }


def test_datastore_generates_service_without_reference(serialize):
    graph, services = serialize({"datastore_active": True})

    assert services == {SERVICE}
    assert (SERVICE, RDF.type, DCAT.DataService) in graph
    assert set(graph.objects(SERVICE, DCAT.endpointURL)) == {
        URIRef(f"{SITE}/api/action/datastore_search?resource_id=resource-id&limit=5")
    }


@pytest.mark.ckan_config("ckanext.dcat.datastore_access_services.enabled", "False")
def test_datastore_service_can_be_disabled(serialize):
    _, services = serialize({"datastore_active": True})
    assert not services


@pytest.mark.parametrize(
    "service_license", ["https://example.org/service-license", None]
)
def test_hvd_service_license_and_category_fallback(
    serialize, package_show, service_license
):
    category = "http://data.europa.eu/bna/c_dd313021"
    resource_license = "https://example.org/resource-license"
    package_show.return_value = {
        "type": "data-service",
        "title": "Weather API",
        "endpoint_url": ["https://example.org/weather"],
        "documentation": ["https://example.org/guide"],
        "license": service_license,
    }
    graph, services = serialize(
        {
            "access_services": [{"uri": f"{SITE}/data-service/weather"}],
            "license": resource_license,
        },
        hvd_category=[category],
    )

    assert services == {SERVICE}
    assert set(graph.objects(SERVICE, DCT.license)) == {
        URIRef(service_license or resource_license)
    }
    assert set(graph.objects(SERVICE, DCATAP.hvdCategory)) == {URIRef(category)}
    assert set(graph.objects(SERVICE, FOAF.page)) == {
        URIRef("https://example.org/guide")
    }
