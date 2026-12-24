import json
from types import SimpleNamespace

from ckanext.data_gov_gr.harvesters.oai_pmh_dcat_harvester import (
    OaiPmhDcatHarvester,
)


def _raise_record(identifier, title, description):
    url = f"https://develop.portal.raise-science.eu/datasets/{identifier}"
    return f"""
    <record>
      <header>
        <identifier>oai:raise:10.83613/raise-dev/dataset/{identifier}</identifier>
        <datestamp>2026-01-23</datestamp>
      </header>
      <metadata>
        <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
                 xmlns:dcat="http://www.w3.org/ns/dcat#"
                 xmlns:dct="http://purl.org/dc/terms/">
          <dcat:Catalog rdf:about="https://example.test/catalog">
            <dcat:dataset rdf:resource="{url}"/>
          </dcat:Catalog>
          <dcat:Dataset rdf:about="{url}">
            <dct:title xml:lang="en">{title}</dct:title>
            <dct:description xml:lang="en">{description}</dct:description>
            <dcat:landingPage rdf:resource="{url}"/>
            <dcat:keyword xml:lang="en">HealthSciences</dcat:keyword>
            <dcat:distribution rdf:resource="{url}#csv"/>
          </dcat:Dataset>
          <dcat:Distribution rdf:about="{url}#csv">
            <dcat:accessURL rdf:resource="{url}"/>
            <dct:format rdf:resource="http://publications.europa.eu/resource/authority/file-type/CSV"/>
          </dcat:Distribution>
        </rdf:RDF>
      </metadata>
    </record>"""


def _raise_oai_page():
    # Keep the original page size and both language samples without a local dump.
    records = [
        _raise_record(
            "08de5ac5-b7de-4862-8b1f-b9582c9b8d3a",
            "2 csv iris Sample Dataset Title",
            "This is a sample dataset description for testing purposes.",
        ),
        _raise_record(
            "08dea5d9-7569-4bfd-8563-5c30372a3ef9",
            "ΗΜΕΡΟΛΟΓΙΟ-ΛΙΑΝΙΚΩΝ-ΤΙΜΩΝ ΚΑΥΣΙΜΩΝ (sample)",
            "ΤΙΜΕΣ ΛΙΑΝΙΚΗΣ ΚΑΥΣΙΜΩΝ ΘΕΣΣΑΛΟΝΙΚΗΣ ΑΠΟ 2007 ΕΩΣ 04-2026",
        ),
    ]
    records.extend(
        _raise_record(f"sample-{n}", f"Dataset {n}", "Sample description")
        for n in range(3, 12)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
        f'<ListRecords>{"".join(records)}</ListRecords>'
        '</OAI-PMH>'
    ).encode("utf-8")


def _harvester():
    harvester = OaiPmhDcatHarvester()
    harvester._names_taken = []
    return harvester


def test_parse_raise_oai_pmh_dcat_records():
    harvester = _harvester()
    content = _raise_oai_page()

    records, resumption_token = harvester._parse_oai_page(
        content,
        {"metadata_prefix": "dcat_ap", "rdf_format": "xml"},
    )

    assert resumption_token is None
    assert len(records) == 11

    first = records[0]
    assert first["oai_identifier"] == (
        "oai:raise:10.83613/raise-dev/dataset/"
        "08de5ac5-b7de-4862-8b1f-b9582c9b8d3a"
    )
    assert first["datestamp"] == "2026-01-23"

    dataset = first["dataset"]
    assert dataset["title"] == "2 csv iris Sample Dataset Title"
    assert dataset["notes"] == "This is a sample dataset description for testing purposes."
    assert dataset["url"] == (
        "https://develop.portal.raise-science.eu/datasets/"
        "08de5ac5-b7de-4862-8b1f-b9582c9b8d3a"
    )
    assert dataset["tags"] == [{"name": "HealthSciences"}]

    assert len(dataset["resources"]) == 1
    resource = dataset["resources"][0]
    assert resource["url"] == dataset["url"]
    assert resource["access_url"] == dataset["url"]
    assert resource["format"] == "http://publications.europa.eu/resource/authority/file-type/CSV"
    assert "download_url" not in resource

    greek = next(
        record
        for record in records
        if "08dea5d9-7569-4bfd-8563-5c30372a3ef9" in record["oai_identifier"]
    )
    assert greek["dataset"]["title"] == "ΗΜΕΡΟΛΟΓΙΟ-ΛΙΑΝΙΚΩΝ-ΤΙΜΩΝ ΚΑΥΣΙΜΩΝ (sample)"
    assert greek["dataset"]["notes"] == (
        "ΤΙΜΕΣ ΛΙΑΝΙΚΗΣ ΚΑΥΣΙΜΩΝ ΘΕΣΣΑΛΟΝΙΚΗΣ ΑΠΟ 2007 ΕΩΣ 04-2026"
    )


def test_load_oai_page_returns_raw_http_bytes(monkeypatch):
    class Response:
        content = "ΗΜΕΡΟΛΟΓΙΟ".encode("utf-8")
        text = "Î\x97Î\x9cÎ\x95Î¡Î\x9fÎ\x9bÎ\x9fÎ\x93Î\x99Î\x9f"

        def raise_for_status(self):
            return None

    class Session:
        headers = {}

        def get(self, url, auth=None, timeout=None):
            return Response()

    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.oai_pmh_dcat_harvester.requests.Session",
        Session,
    )

    content = _harvester()._load_oai_page(
        "https://example.test/oai",
        SimpleNamespace(),
        {"timeout": 60},
    )

    assert content == "ΗΜΕΡΟΛΟΓΙΟ".encode("utf-8")


def test_prepare_dataset_sets_resource_name_from_dataset_title():
    dataset = {
        "name": "raise-fuel-prices",
        "title": "ΗΜΕΡΟΛΟΓΙΟ",
        "resources": [{"url": "https://example.test/dataset"}],
    }

    _harvester()._prepare_dataset(dataset, {}, None, None)

    assert dataset["title"] == "ΗΜΕΡΟΛΟΓΙΟ"
    assert dataset["resources"][0]["name"] == "ΗΜΕΡΟΛΟΓΙΟ"


def test_prepare_dataset_can_build_name_from_dcat_identifier_uuid():
    dataset = {
        "title": "ΗΜΕΡΟΛΟΓΙΟ-ΛΙΑΝΙΚΩΝ-ΤΙΜΩΝ ΚΑΥΣΙΜΩΝ (sample)",
        "extras": [
            {
                "key": "identifier",
                "value": "10.83613/raise-dev/dataset/08dea5d9-7569-4bfd-8563-5c30372a3ef9",
            }
        ],
    }

    _harvester()._prepare_dataset(
        dataset,
        {},
        None,
        None,
        {"dataset_name_prefix_from_identifier": "raise-"},
    )

    assert dataset["name"] == "raise-08dea5d9-7569-4bfd-8563-5c30372a3ef9"


def test_prepare_dataset_falls_back_to_oai_identifier_uuid_for_configured_name():
    dataset = {
        "title": "Dataset χωρίς identifier extra",
    }
    record = {
        "oai_identifier": (
            "oai:raise:10.83613/raise-dev/dataset/"
            "08dea5d9-7569-4bfd-8563-5c30372a3ef9"
        )
    }

    _harvester()._prepare_dataset(
        dataset,
        record,
        None,
        None,
        {"dataset_name_prefix_from_identifier": "raise-"},
    )

    assert dataset["name"] == "raise-08dea5d9-7569-4bfd-8563-5c30372a3ef9"


def test_prepare_dataset_uses_title_name_without_identifier_prefix_config(monkeypatch):
    harvester = _harvester()
    monkeypatch.setattr(harvester, "_gen_new_name", lambda title: "sample")
    dataset = {
        "title": "ΗΜΕΡΟΛΟΓΙΟ-ΛΙΑΝΙΚΩΝ-ΤΙΜΩΝ ΚΑΥΣΙΜΩΝ (sample)",
        "extras": [
            {
                "key": "identifier",
                "value": "10.83613/raise-dev/dataset/08dea5d9-7569-4bfd-8563-5c30372a3ef9",
            }
        ],
    }

    harvester._prepare_dataset(dataset, {}, None, None)

    assert dataset["name"] == "oai-pmh-sample"


def test_build_oai_url_uses_metadata_prefix_and_filters():
    harvester = _harvester()
    url = harvester._build_oai_url(
        "https://example.test/oai",
        {
            "metadata_prefix": "dcat_ap",
            "set": "datasets",
            "from": "2026-01-01",
            "until": "2026-01-31",
        },
    )

    assert url == (
        "https://example.test/oai?verb=ListRecords&metadataPrefix=dcat_ap"
        "&set=datasets&from=2026-01-01&until=2026-01-31"
    )


def test_build_oai_url_with_resumption_token_omits_metadata_prefix():
    harvester = _harvester()
    url = harvester._build_oai_url(
        "https://example.test/oai",
        {"metadata_prefix": "dcat_ap"},
        resumption_token="abc/123",
    )

    assert url == "https://example.test/oai?verb=ListRecords&resumptionToken=abc%2F123"


def test_validate_config_sets_defaults():
    harvester = _harvester()

    config = json.loads(harvester.validate_config(""))

    assert config["metadata_prefix"] == "dcat_ap"
    assert config["rdf_format"] == "xml"


def test_validate_config_accepts_identifier_name_prefix():
    harvester = _harvester()

    config = json.loads(harvester.validate_config(json.dumps({
        "dataset_name_prefix_from_identifier": "raise-",
        "dataset_name_max_length": 80,
    })))

    assert config["dataset_name_prefix_from_identifier"] == "raise-"
    assert config["dataset_name_max_length"] == 80
