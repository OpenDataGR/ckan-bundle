import json
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import ckanext.data_gov_gr.harvesters.wms_harvester as wms_harvester
from ckanext.data_gov_gr.harvesters.wms_harvester import (
    WmsCapabilitiesHarvester,
    normalize_ckan_name,
    parse_wfs_capabilities,
    parse_wfs_capabilities_layer_names,
    parse_wms_capabilities,
)


SAMPLE_WMS = """<?xml version="1.0" encoding="UTF-8"?>
<WMS_Capabilities
    xmlns="http://www.opengis.net/wms"
    xmlns:xlink="http://www.w3.org/1999/xlink"
    version="1.3.0">
  <Service>
    <Name>WMS</Name>
    <Title>Sample WMS</Title>
  </Service>
  <Capability>
    <Layer>
      <Title>Root</Title>
      <Layer queryable="1">
        <Name>gisvec:adm_poi_elstat_oikismos</Name>
        <Title>Οικισμοί</Title>
        <Abstract>Σημειακό σύνολο δεδομένων.</Abstract>
        <KeywordList>
          <Keyword>features</Keyword>
          <Keyword>adm_poi_elstat_oikismos</Keyword>
        </KeywordList>
        <CRS>EPSG:2100</CRS>
        <CRS>CRS:84</CRS>
        <EX_GeographicBoundingBox>
          <westBoundLongitude>23.530561318448495</westBoundLongitude>
          <eastBoundLongitude>26.310326034372753</eastBoundLongitude>
          <southBoundLatitude>34.8003653464092</southBoundLatitude>
          <northBoundLatitude>35.6473513350836</northBoundLatitude>
        </EX_GeographicBoundingBox>
        <Style>
          <Name>gisvec:adm_poi_elstat_oikismos</Name>
          <LegendURL width="22" height="20">
            <Format>image/png</Format>
            <OnlineResource xlink:type="simple" xlink:href="https://example.test/legend.png"/>
          </LegendURL>
        </Style>
      </Layer>
    </Layer>
  </Capability>
</WMS_Capabilities>
"""


SAMPLE_WFS = """<?xml version="1.0" encoding="UTF-8"?>
<wfs:WFS_Capabilities
    xmlns:wfs="http://www.opengis.net/wfs/2.0"
    xmlns:xlink="http://www.w3.org/1999/xlink"
    xmlns:ows="http://www.opengis.net/ows/1.1"
    version="2.0.0">
  <ows:OperationsMetadata>
    <ows:Operation name="GetFeature">
      <ows:DCP>
        <ows:HTTP>
          <ows:Get xlink:href="https://example.test/geoserver/wfs"/>
        </ows:HTTP>
      </ows:DCP>
      <ows:Parameter name="outputFormat">
        <ows:AllowedValues>
          <ows:Value>application/json</ows:Value>
          <ows:Value>csv</ows:Value>
          <ows:Value>SHAPE-ZIP</ows:Value>
          <ows:Value>KML</ows:Value>
        </ows:AllowedValues>
      </ows:Parameter>
    </ows:Operation>
  </ows:OperationsMetadata>
  <wfs:FeatureTypeList>
    <wfs:FeatureType>
      <wfs:Name>gisvec:adm_poi_elstat_oikismos</wfs:Name>
      <wfs:Title>Οικισμοί</wfs:Title>
    </wfs:FeatureType>
    <wfs:FeatureType>
      <wfs:Name>gisvec:wfs_only_layer</wfs:Name>
      <wfs:Title>WFS only</wfs:Title>
    </wfs:FeatureType>
  </wfs:FeatureTypeList>
</wfs:WFS_Capabilities>
"""


class _HarvestObjectField:
    def __eq__(self, _other):
        return self

    def isnot(self, _other):
        return self


class _HarvestObjectModel:
    harvest_job_id = _HarvestObjectField()
    fetch_finished = _HarvestObjectField()


def _patch_wms_fetch_progress_counts(monkeypatch, counts):
    count_iter = iter(counts)

    class Query:
        def __init__(self, count):
            self._count = count

        def filter(self, *_args):
            return self

        def count(self):
            return self._count

    def query(_model):
        return Query(next(count_iter))

    monkeypatch.setattr(wms_harvester, "HarvestObject", _HarvestObjectModel)
    monkeypatch.setattr(
        wms_harvester.model,
        "Session",
        SimpleNamespace(query=query),
    )


def test_log_fetch_progress_logs_wms_layer_context(monkeypatch, caplog):
    _patch_wms_fetch_progress_counts(monkeypatch, [29, 21])
    harvester = WmsCapabilitiesHarvester()
    payload = {
        "dataset_name": "gis-egaleo-wms-only-rasters-map-ras-lso",
        "layer": {
            "name": "Rasters:map_ras_lso",
            "title": "Ορθοφωτοχάρτης LSO",
        },
    }
    harvest_object = SimpleNamespace(
        harvest_job_id="job-1",
        guid="gis-egaleo-wms-only-rasters-map-ras-lso",
        package_id=None,
        content=json.dumps(payload),
        extras=[SimpleNamespace(key="status", value="change")],
    )

    with caplog.at_level(logging.INFO, logger=wms_harvester.log.name):
        harvester._log_fetch_progress(harvest_object)

    assert (
        "[WMS] Processing 22/29: status=change "
        "guid=gis-egaleo-wms-only-rasters-map-ras-lso "
        "dataset=gis-egaleo-wms-only-rasters-map-ras-lso "
        "layer=Rasters:map_ras_lso title=Ορθοφωτοχάρτης LSO"
    ) in caplog.text


def test_log_fetch_progress_logs_wms_delete_context(monkeypatch, caplog):
    _patch_wms_fetch_progress_counts(monkeypatch, [29, 22])
    harvester = WmsCapabilitiesHarvester()
    harvest_object = SimpleNamespace(
        harvest_job_id="job-delete",
        guid="gis-egaleo-wms-only-rasters-map-ras-lso",
        package_id="package-id",
        content=None,
        extras=[SimpleNamespace(key="status", value="delete")],
    )

    with caplog.at_level(logging.INFO, logger=wms_harvester.log.name):
        harvester._log_fetch_progress(harvest_object)

    assert (
        "[WMS] Processing 23/29: status=delete "
        "guid=gis-egaleo-wms-only-rasters-map-ras-lso package_id=package-id"
    ) in caplog.text


SAMPLE_PREFIXED_WFS = """<?xml version="1.0" encoding="UTF-8"?>
<wfs:WFS_Capabilities
    xmlns:wfs="http://www.opengis.net/wfs/2.0"
    xmlns:xlink="http://www.w3.org/1999/xlink"
    xmlns:ows="http://www.opengis.net/ows/1.1"
    version="2.0.0">
  <ows:OperationsMetadata>
    <ows:Operation name="GetFeature">
      <ows:DCP>
        <ows:HTTP>
          <ows:Get xlink:href="https://example.test/mapserver/mapserv"/>
        </ows:HTTP>
      </ows:DCP>
      <ows:Parameter name="outputFormat">
        <ows:AllowedValues>
          <ows:Value>application/json</ows:Value>
        </ows:AllowedValues>
      </ows:Parameter>
    </ows:Operation>
  </ows:OperationsMetadata>
  <wfs:FeatureTypeList>
    <wfs:FeatureType>
      <wfs:Name>ms:corine2018</wfs:Name>
      <wfs:Title>Κάλυψη γης</wfs:Title>
    </wfs:FeatureType>
  </wfs:FeatureTypeList>
</wfs:WFS_Capabilities>
"""


def test_parse_wms_capabilities_extracts_named_layers():
    parsed = parse_wms_capabilities(SAMPLE_WMS)

    assert parsed["service_title"] == "Sample WMS"
    assert len(parsed["layers"]) == 1
    layer = parsed["layers"][0]
    assert layer["name"] == "gisvec:adm_poi_elstat_oikismos"
    assert layer["title"] == "Οικισμοί"
    assert layer["abstract"] == "Σημειακό σύνολο δεδομένων."
    assert layer["keywords"] == ["features", "adm_poi_elstat_oikismos"]
    assert layer["crs"] == ["EPSG:2100", "CRS:84"]
    assert layer["bbox"]["west"] == 23.530561318448495
    assert layer["legend_url"] == "https://example.test/legend.png"


def test_parse_wfs_capabilities_layer_names_extracts_feature_types():
    assert parse_wfs_capabilities_layer_names(SAMPLE_WFS) == {
        "gisvec:adm_poi_elstat_oikismos",
        "gisvec:wfs_only_layer",
    }


def test_parse_wfs_capabilities_extracts_getfeature_metadata():
    parsed = parse_wfs_capabilities(SAMPLE_WFS)

    assert parsed["version"] == "2.0.0"
    assert parsed["getfeature_base_url"] == "https://example.test/geoserver/wfs"
    assert parsed["output_formats"] == {
        "application/json",
        "csv",
        "SHAPE-ZIP",
        "KML",
    }


def test_normalize_ckan_name_keeps_prefix_and_layer_parts():
    assert (
        normalize_ckan_name("gis-perifereia-kritis-selected-1-gisvec:adm_poi")
        == "gis-perifereia-kritis-selected-1-gisvec-adm_poi"
    )


def test_dataset_name_from_layer_name_truncates_with_stable_hash_suffix():
    harvester = WmsCapabilitiesHarvester()
    layer_name = (
        "civilpro:cprot_las_apagorefsi_kykloforias_se_deikti_kindynou_"
        "pyrkagias_4_v"
    )

    dataset_name = harvester._dataset_name_from_layer_name(
        "gis-perifereia-kritis-wms-1-",
        layer_name,
        {},
    )

    assert len(dataset_name) <= 100
    assert dataset_name.startswith("gis-perifereia-kritis-wms-1-civilpro-cprot")
    assert dataset_name == harvester._dataset_name_from_layer_name(
        "gis-perifereia-kritis-wms-1-",
        layer_name,
        {},
    )


def test_verify_ssl_can_be_disabled_from_config():
    harvester = WmsCapabilitiesHarvester()

    assert harvester._verify_ssl({}) is True
    assert harvester._verify_ssl({"disable_ssl_verification": False}) is True
    assert harvester._verify_ssl({"disable_ssl_verification": "false"}) is True
    assert harvester._verify_ssl({"disable_ssl_verification": True}) is False
    assert harvester._verify_ssl({"disable_ssl_verification": "true"}) is False


def test_package_dict_uses_configured_prefix_and_three_resources(monkeypatch):
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "layer": layer,
        "dataset_name": normalize_ckan_name(
            "gis-perifereia-kritis-selected-1-%s" % layer["name"]
        ),
        "guid": "gis-perifereia-kritis-selected-1-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": (
            "https://gis.crete.gov.gr/geoserver/wms?"
            "service=WMS&request=GetCapabilities&version=1.3.0"
        ),
    }
    config = {
        "wms_preview_base_url": "https://gis.crete.gov.gr/geoserver/wms#",
        "wfs_capabilities_url": (
            "https://gis.crete.gov.gr/geoserver/wfs?"
            "service=WFS&request=GetCapabilities&version=2.0.0"
        ),
    }
    harvester = WmsCapabilitiesHarvester()
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_dataset_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.ensure_applicable_legislation",
        lambda package_dict, protected=False: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_resource_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.preserve_resource_ids_by_url",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(harvester, "_source_package", lambda harvest_object: None)

    package_dict = harvester._package_dict_from_payload(
        payload,
        SimpleNamespace(),
        config,
    )

    assert package_dict["name"] == "gis-perifereia-kritis-selected-1-gisvec-adm_poi_elstat_oikismos"
    assert package_dict["title_translated"] == {"el": "Οικισμοί", "en": "Οικισμοί"}
    assert package_dict["notes_translated"]["el"] == "Σημειακό σύνολο δεδομένων."
    assert package_dict["dcat_type"] == [
        "http://publications.europa.eu/resource/authority/dataset-type/GEOSPATIAL"
    ]
    assert package_dict["spatial_coverage"][0]["text"] == ""
    assert package_dict["tag_string"] == "features"
    assert "gisvec-adm_poi_elstat_oikismos" not in package_dict["tag_string"]
    assert "adm_poi_elstat_oikismos" not in package_dict["tag_string"]
    assert len(package_dict["resources"]) == 3
    assert package_dict["resources"][0]["url"] == (
        "https://gis.crete.gov.gr/geoserver/wms#gisvec:adm_poi_elstat_oikismos"
    )
    assert package_dict["resources"][0]["access_url"] == (
        "https://gis.crete.gov.gr/geoserver/wms#gisvec:adm_poi_elstat_oikismos"
    )
    assert "download_url" not in package_dict["resources"][0]
    assert package_dict["resources"][1]["url"] == payload["source_url"]
    assert package_dict["resources"][1]["access_url"] == payload["source_url"]
    assert package_dict["resources"][1]["download_url"] == payload["source_url"]
    assert package_dict["resources"][1]["mimetype"] == (
        "https://www.iana.org/assignments/media-types/application/xml"
    )
    assert package_dict["resources"][2]["url"] == config["wfs_capabilities_url"]
    assert package_dict["resources"][2]["access_url"] == config["wfs_capabilities_url"]
    assert package_dict["resources"][2]["download_url"] == config["wfs_capabilities_url"]
    assert package_dict["resources"][2]["mimetype"] == (
        "https://www.iana.org/assignments/media-types/application/xml"
    )
    for resource in package_dict["resources"]:
        assert "gisvec:adm_poi_elstat_oikismos" in resource["name_translated"]["el"]
        assert "gisvec:adm_poi_elstat_oikismos" in resource["description_translated"]["el"]


def test_preview_resource_can_use_dataset_url_for_access_and_download(monkeypatch):
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "layer": layer,
        "dataset_name": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "guid": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": "https://example.test/geoserver/wms?service=WMS",
    }
    config = {
        "wms_preview_base_url": "https://example.test/geoserver/wms#",
        "wms_preview_resource_urls_use_dataset_url": True,
    }
    monkeypatch.setitem(
        wms_harvester.toolkit.config,
        "ckan.site_url",
        "https://catalog.example.test/",
    )
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._resources(layer, payload, config)

    assert resources[0]["url"] == (
        "https://example.test/geoserver/wms#gisvec:adm_poi_elstat_oikismos"
    )
    assert resources[0]["access_url"] == (
        "https://catalog.example.test/dataset/"
        "gis-prefix-gisvec-adm_poi_elstat_oikismos"
    )
    assert resources[0]["download_url"] == resources[0]["access_url"]


def test_resources_include_configured_wfs_download_resources_before_capabilities():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "layer": layer,
        "dataset_name": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "guid": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": "https://example.test/geoserver/wms?service=WMS",
        "wfs": {
            "layer_available": True,
            "version": "2.0.0",
            "getfeature_base_url": "https://example.test/geoserver/wfs",
            "output_formats": ["application/json", "csv", "SHAPE-ZIP", "KML"],
        },
    }
    config = {
        "wms_preview_base_url": "https://example.test/geoserver/wms#",
        "wfs_capabilities_url": "https://example.test/geoserver/wfs?service=WFS",
        "wfs_download_resources": [
            {
                "format": "GeoJSON",
                "output_format": "application/json",
                "base_url": "http://example.test/geoserver/wfs",
                "mimetype": (
                    "https://www.iana.org/assignments/media-types/"
                    "application/geo+json"
                ),
            },
            {"format": "CSV", "output_format": "csv"},
            {"format": "SHAPE-ZIP", "output_format": "SHAPE-ZIP"},
            {"format": "KML", "output_format": "KML"},
        ],
    }
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._resources(layer, payload, config)

    assert [resource["format"] for resource in resources] == [
        "WMS",
        "GeoJSON",
        "CSV",
        "SHAPE-ZIP",
        "KML",
        "XML",
        "XML",
    ]
    download_resources = resources[1:5]
    for resource in download_resources:
        assert "name" not in resource
        assert resource["name_translated"] == resource["description_translated"]
        assert resource["resource_locator_protocol"] == "OGC:WFS"
        assert resource["download_url"] == resource["url"]
        assert resource["access_url"] == resource["url"]
        assert "request=GetFeature" in resource["url"]
        assert "typeNames=gisvec%3Aadm_poi_elstat_oikismos" in resource["url"]
    assert download_resources[0]["mimetype"] == (
        "https://www.iana.org/assignments/media-types/application/geo+json"
    )
    assert download_resources[0]["url"].startswith(
        "http://example.test/geoserver/wfs?"
    )
    assert download_resources[1]["url"].startswith(
        "https://example.test/geoserver/wfs?"
    )
    assert "mimetype" not in download_resources[1]
    for resource in resources[5:]:
        assert resource["access_url"] == resource["url"]
        assert resource["download_url"] == resource["url"]
        assert resource["mimetype"] == (
            "https://www.iana.org/assignments/media-types/application/xml"
        )


def test_wfs_download_resource_uses_resource_base_url_without_global_base_url():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "wfs": {
            "layer_available": True,
            "version": "2.0.0",
            "getfeature_base_url": "",
            "output_formats": ["application/json"],
        },
    }
    config = {
        "wfs_download_resources": [
            {
                "format": "GeoJSON",
                "output_format": "application/json",
                "base_url": "http://example.test/geoserver/wfs",
            },
        ],
    }
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._wfs_download_resources(layer, payload, config)

    assert len(resources) == 1
    assert resources[0]["url"].startswith("http://example.test/geoserver/wfs?")
    assert "request=GetFeature" in resources[0]["url"]


def test_wfs_download_resource_uses_mapped_feature_type_name():
    layer = {
        "name": "corine2018",
    }
    payload = {
        "wfs": {
            "layer_available": True,
            "feature_type_name": "ms:corine2018",
            "version": "2.0.0",
            "getfeature_base_url": "https://example.test/mapserver/mapserv",
            "output_formats": ["application/json"],
        },
    }
    config = {
        "wfs_download_resources": [
            {"format": "GeoJSON", "output_format": "application/json"},
        ],
    }
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._wfs_download_resources(layer, payload, config)

    assert len(resources) == 1
    assert "typeNames=ms%3Acorine2018" in resources[0]["url"]
    assert "typeNames=corine2018" not in resources[0]["url"]


def test_resources_include_configured_wms_getmap_resource_after_preview():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "source_url": "https://example.test/geoserver/wms?service=WMS",
    }
    config = {
        "wms_preview_base_url": "https://example.test/geoserver/wms#",
        "wms_getmap_resources": [
            {
                "format": "PNG",
                "image_format": "image/png",
                "width": 512,
                "height": 256,
                "crs": "CRS:84",
                "transparent": "false",
            },
        ],
    }
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._resources(layer, payload, config)

    assert [resource["format"] for resource in resources] == [
        "WMS",
        "PNG",
        "XML",
    ]
    getmap_resource = resources[1]
    assert getmap_resource["resource_locator_protocol"] == "OGC:WMS"
    assert getmap_resource["access_url"] == getmap_resource["url"]
    assert getmap_resource["download_url"] == getmap_resource["url"]
    assert (
        getmap_resource["mimetype"]
        == "https://www.iana.org/assignments/media-types/image/png"
    )
    assert "request=GetMap" in getmap_resource["url"]
    assert "layers=gisvec%3Aadm_poi_elstat_oikismos" in getmap_resource["url"]
    assert "crs=CRS%3A84" in getmap_resource["url"]
    assert (
        "bbox=23.530561318448495%2C34.8003653464092%2C"
        "26.310326034372753%2C35.6473513350836"
    ) in getmap_resource["url"]
    assert "width=512" in getmap_resource["url"]
    assert "height=256" in getmap_resource["url"]
    assert "format=image%2Fpng" in getmap_resource["url"]
    assert "transparent=false" in getmap_resource["url"]


def test_wms_getmap_resources_require_bbox():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = dict(parsed["layers"][0])
    layer["bbox"] = None
    config = {
        "wms_getmap_resources": [
            {"format": "PNG", "image_format": "image/png"},
        ],
    }
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._wms_getmap_resources(
        layer,
        {"source_url": "https://example.test/geoserver/wms?service=WMS"},
        config,
    )

    assert resources == []


def test_wms_getmap_resource_can_preserve_base_url_query():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    config = {
        "wms_getmap_base_url": (
            "https://example.test/mapserver/mapserv?"
            "map=C%3A%5CConsortis%5Cdata%5Cthermaikos.map"
        ),
        "wms_getmap_base_url_preserve_query": True,
        "wms_getmap_resources": [
            {
                "format": "PNG",
                "image_format": "image/png",
                "crs": "CRS:84",
            },
        ],
    }
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._wms_getmap_resources(layer, {}, config)

    assert len(resources) == 1
    assert resources[0]["url"].startswith(
        "https://example.test/mapserver/mapserv?"
        "map=C%3A%5CConsortis%5Cdata%5Cthermaikos.map&"
    )
    assert "request=GetMap" in resources[0]["url"]
    assert "layers=gisvec%3Aadm_poi_elstat_oikismos" in resources[0]["url"]


def test_wms_getmap_resources_skip_wfs_available_layer_when_configured():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "source_url": "https://example.test/geoserver/wms?service=WMS",
        "wfs": {"layer_available": True},
    }
    config = {
        "wms_getmap_resources": [
            {"format": "PNG", "image_format": "image/png", "crs": "CRS:84"},
        ],
        "skip_wms_getmap_resources_when_layer_present_in_wfs_capabilities": True,
    }
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._wms_getmap_resources(layer, payload, config)

    assert resources == []


def test_wms_getmap_resources_keep_wms_only_layer_when_skip_wfs_available_configured():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "source_url": "https://example.test/geoserver/wms?service=WMS",
        "wfs": {"layer_available": False},
    }
    config = {
        "wms_getmap_resources": [
            {"format": "PNG", "image_format": "image/png", "crs": "CRS:84"},
        ],
        "skip_wms_getmap_resources_when_layer_present_in_wfs_capabilities": True,
    }
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._wms_getmap_resources(layer, payload, config)

    assert [resource["format"] for resource in resources] == ["PNG"]
    assert "request=GetMap" in resources[0]["url"]


def test_wms_getmap_resources_keep_wfs_available_layer_by_default():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "source_url": "https://example.test/geoserver/wms?service=WMS",
        "wfs": {"layer_available": True},
    }
    config = {
        "wms_getmap_resources": [
            {"format": "PNG", "image_format": "image/png", "crs": "CRS:84"},
        ],
    }
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._wms_getmap_resources(layer, payload, config)

    assert [resource["format"] for resource in resources] == ["PNG"]


def test_requires_wfs_capabilities_for_wms_getmap_skip_wfs_available_flag():
    harvester = WmsCapabilitiesHarvester()

    assert harvester._requires_wfs_capabilities({
        "skip_wms_getmap_resources_when_layer_present_in_wfs_capabilities": True,
    })


def test_resources_skip_unsupported_wfs_download_output_format():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "source_url": "https://example.test/geoserver/wms?service=WMS",
        "wfs": {
            "layer_available": True,
            "version": "2.0.0",
            "getfeature_base_url": "https://example.test/geoserver/wfs",
            "output_formats": ["application/json"],
        },
    }
    config = {
        "wfs_download_resources": [
            {"format": "GeoJSON", "output_format": "application/json"},
            {"format": "CSV", "output_format": "csv"},
        ],
    }
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._resources(layer, payload, config)

    assert [resource["format"] for resource in resources] == [
        "GeoJSON",
        "XML",
    ]


def test_resources_skip_wfs_capabilities_resource_for_wms_only_layer():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "source_url": "https://example.test/geoserver/wms?service=WMS",
        "wfs": {
            "layer_available": False,
            "version": "2.0.0",
            "getfeature_base_url": "https://example.test/geoserver/wfs",
            "output_formats": ["application/json"],
        },
    }
    config = {
        "wfs_capabilities_url": "https://example.test/geoserver/wfs?service=WFS",
        "skip_wfs_capabilities_resource_when_layer_missing_from_wfs_capabilities": True,
    }
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._resources(layer, payload, config)

    assert [resource["resource_locator_protocol"] for resource in resources] == [
        "OGC:WMS",
    ]


def test_resources_keep_wfs_capabilities_resource_for_wfs_available_layer():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "source_url": "https://example.test/geoserver/wms?service=WMS",
        "wfs": {
            "layer_available": True,
            "version": "2.0.0",
            "getfeature_base_url": "https://example.test/geoserver/wfs",
            "output_formats": ["application/json"],
        },
    }
    config = {
        "wfs_capabilities_url": "https://example.test/geoserver/wfs?service=WFS",
        "skip_wfs_capabilities_resource_when_layer_missing_from_wfs_capabilities": True,
    }
    harvester = WmsCapabilitiesHarvester()

    resources = harvester._resources(layer, payload, config)

    assert [resource["resource_locator_protocol"] for resource in resources] == [
        "OGC:WMS",
        "OGC:WFS",
    ]


def test_wfs_getfeature_url_uses_type_name_for_wfs_1_versions():
    harvester = WmsCapabilitiesHarvester()

    url = harvester._wfs_getfeature_url(
        base_url="https://example.test/geoserver/wfs",
        layer_name="gisvec:adm_poi_elstat_oikismos",
        version="1.1.0",
        output_format="json",
        extra_params={"srsName": "EPSG:4326"},
    )

    assert "typeName=gisvec%3Aadm_poi_elstat_oikismos" in url
    assert "typeNames=" not in url
    assert url.endswith("&srsName=EPSG%3A4326")


def test_package_dict_passes_wfs_download_resources_to_preserve_ids(monkeypatch):
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "layer": layer,
        "dataset_name": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "guid": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": "https://example.test/geoserver/wms?service=WMS",
        "wfs": {
            "layer_available": True,
            "version": "2.0.0",
            "getfeature_base_url": "https://example.test/geoserver/wfs",
            "output_formats": ["application/json"],
        },
    }
    config = {
        "wfs_download_resources": [
            {"format": "GeoJSON", "output_format": "application/json"},
        ],
    }
    harvester = WmsCapabilitiesHarvester()
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_dataset_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.ensure_applicable_legislation",
        lambda package_dict, protected=False: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_resource_fields_from_config",
        lambda package_dict, harvest_object: None,
    )

    def fake_preserve_resource_ids(package_dict, harvest_object):
        for resource in package_dict["resources"]:
            if resource.get("format") == "GeoJSON":
                resource["id"] = "existing-geojson-resource-id"

    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.preserve_resource_ids_by_url",
        fake_preserve_resource_ids,
    )
    monkeypatch.setattr(harvester, "_source_package", lambda harvest_object: None)

    package_dict = harvester._package_dict_from_payload(
        payload,
        SimpleNamespace(),
        config,
    )

    geojson_resource = package_dict["resources"][0]
    assert geojson_resource["format"] == "GeoJSON"
    assert geojson_resource["id"] == "existing-geojson-resource-id"


def test_package_dict_can_include_layer_name_keywords(monkeypatch):
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "layer": layer,
        "dataset_name": "gis-perifereia-kritis-selected-1-gisvec-adm_poi_elstat_oikismos",
        "guid": "gis-perifereia-kritis-selected-1-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": "https://gis.crete.gov.gr/geoserver/wms?service=WMS",
    }
    config = {
        "include_layer_name_keywords": True,
    }
    harvester = WmsCapabilitiesHarvester()
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_dataset_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.ensure_applicable_legislation",
        lambda package_dict, protected=False: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_resource_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.preserve_resource_ids_by_url",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(harvester, "_source_package", lambda harvest_object: None)

    package_dict = harvester._package_dict_from_payload(
        payload,
        SimpleNamespace(),
        config,
    )

    assert package_dict["tag_string"] == "features, adm_poi_elstat_oikismos"


def test_package_dict_skips_keywords_matching_configured_patterns(monkeypatch):
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = dict(parsed["layers"][0])
    layer["keywords"] = [
        "v_daokt_cha_elaiourgikoi_foreis",
        "ckan.daokt_her_katastimata_emporias_georgikon_farmakon",
        "GeoTIFF",
        "WMS",
    ]
    payload = {
        "layer": layer,
        "dataset_name": "gis-perifereia-kritis-selected-1-gisvec-adm_poi_elstat_oikismos",
        "guid": "gis-perifereia-kritis-selected-1-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": "https://gis.crete.gov.gr/geoserver/wms?service=WMS",
    }
    config = {
        "skip_keywords_matching": [
            "^v_[a-z0-9_]+$",
            "^ckan-daokt_her_.*$",
        ],
    }
    harvester = WmsCapabilitiesHarvester()
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_dataset_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.ensure_applicable_legislation",
        lambda package_dict, protected=False: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_resource_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.preserve_resource_ids_by_url",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(harvester, "_source_package", lambda harvest_object: None)

    package_dict = harvester._package_dict_from_payload(
        payload,
        SimpleNamespace(),
        config,
    )

    assert package_dict["tag_string"] == "geotiff, wms"


def test_package_dict_skips_tags_shorter_than_ckan_minimum(monkeypatch):
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = dict(parsed["layers"][0])
    layer["keywords"] = ["v", "WMS"]
    payload = {
        "layer": layer,
        "dataset_name": "gis-perifereia-kritis-selected-1-gisvec-adm_poi_elstat_oikismos",
        "guid": "gis-perifereia-kritis-selected-1-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": "https://gis.crete.gov.gr/geoserver/wms?service=WMS",
    }
    harvester = WmsCapabilitiesHarvester()
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_dataset_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.ensure_applicable_legislation",
        lambda package_dict, protected=False: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_resource_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.preserve_resource_ids_by_url",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(harvester, "_source_package", lambda harvest_object: None)

    package_dict = harvester._package_dict_from_payload(
        payload,
        SimpleNamespace(),
        {},
    )

    assert package_dict["tag_string"] == "wms"


def test_tag_string_appends_configured_default_tags():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = dict(parsed["layers"][0])
    layer["keywords"] = ["features"]
    harvester = WmsCapabilitiesHarvester()

    tag_string = harvester._tag_string(
        layer,
        {
            "default_tags": ["GIS", "INSPIRE", "γεωχωρικά"],
        },
    )

    assert tag_string == "features, gis, inspire, γεωχωρικά"


def test_tag_string_deduplicates_default_tags_after_normalization():
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = dict(parsed["layers"][0])
    layer["keywords"] = ["features", "INSPIRE"]
    harvester = WmsCapabilitiesHarvester()

    tag_string = harvester._tag_string(
        layer,
        {
            "default_tags": ["inspire", "Geo Data", "x", ""],
        },
    )

    assert tag_string == "features, inspire, geo-data"


def test_package_dict_applies_default_dataset_fields_from_harvest_config(monkeypatch):
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "layer": layer,
        "dataset_name": "gis-perifereia-kritis-selected-1-gisvec-adm_poi_elstat_oikismos",
        "guid": "gis-perifereia-kritis-selected-1-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": "https://gis.crete.gov.gr/geoserver/wms?service=WMS",
    }
    config = {
        "default_dataset_fields": {
            "hvd_category": ["http://data.europa.eu/bna/c_ac64a52d"],
        },
    }
    harvest_object = SimpleNamespace(
        job=SimpleNamespace(
            source=SimpleNamespace(config=json.dumps(config)),
        ),
    )
    harvester = WmsCapabilitiesHarvester()
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.ensure_applicable_legislation",
        lambda package_dict, protected=False: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_resource_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.preserve_resource_ids_by_url",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(harvester, "_source_package", lambda harvest_object: None)

    package_dict = harvester._package_dict_from_payload(
        payload,
        harvest_object,
        config,
    )

    assert package_dict["hvd_category"] == ["http://data.europa.eu/bna/c_ac64a52d"]


def test_package_dict_preserves_existing_theme_when_configured(monkeypatch):
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "layer": layer,
        "dataset_name": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "guid": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": "https://gis.crete.gov.gr/geoserver/wms?service=WMS",
    }
    config = {"preserve_existing_theme": True}
    existing_theme = [
        "http://publications.europa.eu/resource/authority/data-theme/ENVI"
    ]
    harvest_object = SimpleNamespace(
        package_id="existing-package-id",
        job=SimpleNamespace(source=SimpleNamespace(config=json.dumps(config))),
    )
    harvester = WmsCapabilitiesHarvester()
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.ensure_applicable_legislation",
        lambda package_dict, protected=False: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_resource_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.preserve_resource_ids_by_url",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(harvester, "_source_package", lambda harvest_object: None)
    monkeypatch.setattr(harvester, "_get_user_name", lambda: "harvest")

    def fake_get_action(name):
        assert name == "package_show"
        return lambda context, data_dict: {"theme": existing_theme}

    monkeypatch.setattr(wms_harvester.toolkit, "get_action", fake_get_action)

    package_dict = harvester._package_dict_from_payload(
        payload,
        harvest_object,
        config,
    )

    assert package_dict["theme"] == existing_theme


def test_package_dict_does_not_preserve_existing_theme_for_new_layer(monkeypatch):
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "layer": layer,
        "dataset_name": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "guid": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": "https://gis.crete.gov.gr/geoserver/wms?service=WMS",
    }
    config = {"preserve_existing_theme": True}
    harvest_object = SimpleNamespace(
        job=SimpleNamespace(source=SimpleNamespace(config=json.dumps(config))),
    )
    harvester = WmsCapabilitiesHarvester()
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.ensure_applicable_legislation",
        lambda package_dict, protected=False: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_resource_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.preserve_resource_ids_by_url",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(harvester, "_source_package", lambda harvest_object: None)
    monkeypatch.setattr(
        wms_harvester.toolkit,
        "get_action",
        lambda name: (_ for _ in ()).throw(AssertionError("unexpected package_show")),
    )

    package_dict = harvester._package_dict_from_payload(
        payload,
        harvest_object,
        config,
    )

    assert "theme" not in package_dict


def test_package_dict_configured_theme_wins_over_preserved_theme(monkeypatch):
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "layer": layer,
        "dataset_name": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "guid": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": "https://gis.crete.gov.gr/geoserver/wms?service=WMS",
    }
    configured_theme = [
        "http://publications.europa.eu/resource/authority/data-theme/REGI"
    ]
    config = {
        "preserve_existing_theme": True,
        "default_dataset_fields": {
            "theme": configured_theme,
        },
    }
    harvest_object = SimpleNamespace(
        package_id="existing-package-id",
        job=SimpleNamespace(source=SimpleNamespace(config=json.dumps(config))),
    )
    harvester = WmsCapabilitiesHarvester()
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.ensure_applicable_legislation",
        lambda package_dict, protected=False: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_resource_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.preserve_resource_ids_by_url",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(harvester, "_source_package", lambda harvest_object: None)
    monkeypatch.setattr(
        wms_harvester.toolkit,
        "get_action",
        lambda name: (_ for _ in ()).throw(AssertionError("unexpected package_show")),
    )

    package_dict = harvester._package_dict_from_payload(
        payload,
        harvest_object,
        config,
    )

    assert package_dict["theme"] == configured_theme


def test_package_dict_applies_default_resource_fields_from_harvest_config(monkeypatch):
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "layer": layer,
        "dataset_name": "gis-perifereia-kritis-selected-1-gisvec-adm_poi_elstat_oikismos",
        "guid": "gis-perifereia-kritis-selected-1-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": "https://gis.crete.gov.gr/geoserver/wms?service=WMS",
    }
    config = {
        "wms_preview_base_url": "https://gis.crete.gov.gr/geoserver/wms#",
        "wfs_capabilities_url": "https://gis.crete.gov.gr/geoserver/wfs?service=WFS",
        "default_resource_fields": {
            "license": "http://publications.europa.eu/resource/authority/licence/CC_BY_4_0",
        },
    }
    harvest_object = SimpleNamespace(
        job=SimpleNamespace(
            source=SimpleNamespace(config=json.dumps(config)),
        ),
    )
    harvester = WmsCapabilitiesHarvester()
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_dataset_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.ensure_applicable_legislation",
        lambda package_dict, protected=False: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.preserve_resource_ids_by_url",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(harvester, "_source_package", lambda harvest_object: None)

    package_dict = harvester._package_dict_from_payload(
        payload,
        harvest_object,
        config,
    )

    assert len(package_dict["resources"]) == 3
    for resource in package_dict["resources"]:
        assert (
            resource["license"]
            == "http://publications.europa.eu/resource/authority/licence/CC_BY_4_0"
        )


def test_title_matches_layer_name_detects_non_descriptive_titles():
    harvester = WmsCapabilitiesHarvester()

    assert harvester._title_matches_layer_name({
        "name": "agricultureypaat:agr_her_17_geo_0_a_vatheia_1940_dia_1a_3",
        "title": "agr_her_17_geo_0_a_vatheia_1940_dia_1a_3",
    })
    assert harvester._title_matches_layer_name({
        "name": "agricultureypaat:agr_her_17_geo_0_a_vatheia_1940_dia_1a_3",
        "title": "agricultureypaat:agr_her_17_geo_0_a_vatheia_1940_dia_1a_3",
    })
    assert harvester._title_matches_layer_name({
        "name": "rym_pireaus:rym_ras_010490FS000349_1932E",
        "title": "rym_ras_010490FS000349-1932E",
    })
    assert not harvester._title_matches_layer_name({
        "name": "gisvec:adm_poi_elstat_oikismos",
        "title": "Οικισμοί",
    })


def test_package_dict_prefixes_title_translated_for_layer_name_titles(monkeypatch):
    layer = {
        "name": "workspace:technical_layer",
        "title": "technical_layer",
        "abstract": "",
        "keywords": [],
        "crs": [],
        "bbox": None,
        "legend_url": "",
    }
    payload = {
        "layer": layer,
        "dataset_name": "gis-prefix-workspace-technical_layer",
        "guid": "gis-prefix-workspace-technical_layer",
        "service_title": "Sample WMS",
        "source_url": "",
    }
    config = {
        "include_only_datasets_when_title_matches_layer_name": True,
        "title_prefix_for_layer_name_titles": "Layer-επίπεδο: ",
    }
    harvester = WmsCapabilitiesHarvester()
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_dataset_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.ensure_applicable_legislation",
        lambda package_dict, protected=False: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_resource_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.preserve_resource_ids_by_url",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(harvester, "_source_package", lambda harvest_object: None)

    package_dict = harvester._package_dict_from_payload(
        payload,
        SimpleNamespace(),
        config,
    )

    assert package_dict["title"] == "technical_layer"
    assert package_dict["title_translated"] == {
        "el": "Layer-επίπεδο: technical_layer",
        "en": "Layer-επίπεδο: technical_layer",
    }


def test_package_dict_does_not_prefix_descriptive_title_translated(monkeypatch):
    parsed = parse_wms_capabilities(SAMPLE_WMS)
    layer = parsed["layers"][0]
    payload = {
        "layer": layer,
        "dataset_name": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "guid": "gis-prefix-gisvec-adm_poi_elstat_oikismos",
        "service_title": parsed["service_title"],
        "source_url": "",
    }
    config = {
        "title_prefix_for_layer_name_titles": "Layer-επίπεδο: ",
    }
    harvester = WmsCapabilitiesHarvester()
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_dataset_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.ensure_applicable_legislation",
        lambda package_dict, protected=False: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.apply_default_resource_fields_from_config",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.preserve_resource_ids_by_url",
        lambda package_dict, harvest_object: None,
    )
    monkeypatch.setattr(harvester, "_source_package", lambda harvest_object: None)

    package_dict = harvester._package_dict_from_payload(
        payload,
        SimpleNamespace(),
        config,
    )

    assert package_dict["title"] == "Οικισμοί"
    assert package_dict["title_translated"] == {
        "el": "Οικισμοί",
        "en": "Οικισμοί",
    }


def test_gather_stage_skips_layers_when_title_matches_layer_name(monkeypatch):
    config = {
        "dataset_name_prefix_from_layer_name": "gis-prefix-",
        "skip_dataset_when_title_matches_layer_name": True,
    }
    harvest_job = SimpleNamespace(
        source=SimpleNamespace(
            id="source-id",
            url="https://gis.crete.gov.gr/geoserver/wms?service=WMS",
            config=json.dumps(config),
        ),
    )
    harvester = WmsCapabilitiesHarvester()
    saved_objects = []

    monkeypatch.setattr(harvester, "_load_capabilities", lambda job, conf: SAMPLE_WMS)
    monkeypatch.setattr(harvester, "_existing_guid_to_package_id", lambda job: {})
    monkeypatch.setattr(harvester, "_mark_datasets_for_deletion", lambda guids, job: [])

    def fake_harvest_object(**kwargs):
        obj = Mock()
        obj.id = "object-%d" % (len(saved_objects) + 1)
        obj.kwargs = kwargs
        obj.save.side_effect = lambda: saved_objects.append(obj)
        return obj

    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.HarvestObject",
        fake_harvest_object,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.parse_wms_capabilities",
        lambda content: {
            "service_title": "Sample WMS",
            "layers": [
                {
                    "name": "workspace:technical_layer",
                    "title": "technical_layer",
                    "abstract": "",
                    "keywords": [],
                    "crs": [],
                    "bbox": None,
                    "legend_url": "",
                },
                parse_wms_capabilities(SAMPLE_WMS)["layers"][0],
            ],
        },
    )

    object_ids = harvester.gather_stage(harvest_job)

    assert object_ids == ["object-1"]
    assert len(saved_objects) == 1
    assert saved_objects[0].kwargs["guid"] == (
        "gis-prefix-gisvec-adm_poi_elstat_oikismos"
    )


def test_gather_stage_includes_only_layers_when_title_matches_layer_name(monkeypatch):
    config = {
        "dataset_name_prefix_from_layer_name": "gis-prefix-",
        "include_only_datasets_when_title_matches_layer_name": True,
    }
    harvest_job = SimpleNamespace(
        source=SimpleNamespace(
            id="source-id",
            url="https://gis.crete.gov.gr/geoserver/wms?service=WMS",
            config=json.dumps(config),
        ),
    )
    harvester = WmsCapabilitiesHarvester()
    saved_objects = []

    monkeypatch.setattr(harvester, "_load_capabilities", lambda job, conf: SAMPLE_WMS)
    monkeypatch.setattr(harvester, "_existing_guid_to_package_id", lambda job: {})
    monkeypatch.setattr(harvester, "_mark_datasets_for_deletion", lambda guids, job: [])

    def fake_harvest_object(**kwargs):
        obj = Mock()
        obj.id = "object-%d" % (len(saved_objects) + 1)
        obj.kwargs = kwargs
        obj.save.side_effect = lambda: saved_objects.append(obj)
        return obj

    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.HarvestObject",
        fake_harvest_object,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.parse_wms_capabilities",
        lambda content: {
            "service_title": "Sample WMS",
            "layers": [
                parse_wms_capabilities(SAMPLE_WMS)["layers"][0],
                {
                    "name": "workspace:technical_layer",
                    "title": "technical_layer",
                    "abstract": "",
                    "keywords": [],
                    "crs": [],
                    "bbox": None,
                    "legend_url": "",
                },
            ],
        },
    )

    object_ids = harvester.gather_stage(harvest_job)

    assert object_ids == ["object-1"]
    assert len(saved_objects) == 1
    assert saved_objects[0].kwargs["guid"] == "gis-prefix-workspace-technical_layer"


def test_gather_stage_skips_layers_missing_from_wfs_capabilities(monkeypatch):
    config = {
        "dataset_name_prefix_from_layer_name": "gis-prefix-",
        "skip_dataset_when_layer_missing_from_wfs_capabilities": True,
        "wfs_capabilities_file": "/tmp/wfs.xml",
    }
    harvest_job = SimpleNamespace(
        source=SimpleNamespace(
            id="source-id",
            url="https://gis.crete.gov.gr/geoserver/wms?service=WMS",
            config=json.dumps(config),
        ),
    )
    harvester = WmsCapabilitiesHarvester()
    saved_objects = []

    monkeypatch.setattr(harvester, "_load_capabilities", lambda job, conf: SAMPLE_WMS)
    monkeypatch.setattr(harvester, "_load_wfs_capabilities", lambda job, conf: SAMPLE_WFS)
    monkeypatch.setattr(harvester, "_existing_guid_to_package_id", lambda job: {})
    monkeypatch.setattr(harvester, "_mark_datasets_for_deletion", lambda guids, job: [])

    def fake_harvest_object(**kwargs):
        obj = Mock()
        obj.id = "object-%d" % (len(saved_objects) + 1)
        obj.kwargs = kwargs
        obj.save.side_effect = lambda: saved_objects.append(obj)
        return obj

    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.HarvestObject",
        fake_harvest_object,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.parse_wms_capabilities",
        lambda content: {
            "service_title": "Sample WMS",
            "layers": [
                parse_wms_capabilities(SAMPLE_WMS)["layers"][0],
                {
                    "name": "gisvec:wms_only_layer",
                    "title": "WMS only layer",
                    "abstract": "",
                    "keywords": [],
                    "crs": [],
                    "bbox": None,
                    "legend_url": "",
                },
            ],
        },
    )

    object_ids = harvester.gather_stage(harvest_job)

    assert object_ids == ["object-1"]
    assert len(saved_objects) == 1
    assert saved_objects[0].kwargs["guid"] == (
        "gis-prefix-gisvec-adm_poi_elstat_oikismos"
    )


def test_gather_stage_matches_prefixed_wfs_feature_type_names(monkeypatch):
    config = {
        "dataset_name_prefix_from_layer_name": "gis-prefix-",
        "skip_dataset_when_layer_missing_from_wfs_capabilities": True,
        "wfs_capabilities_file": "/tmp/wfs.xml",
        "wfs_layer_name_prefix": "ms:",
    }
    harvest_job = SimpleNamespace(
        source=SimpleNamespace(
            id="source-id",
            url="https://example.test/mapserver/mapserv?service=WMS",
            config=json.dumps(config),
        ),
    )
    harvester = WmsCapabilitiesHarvester()
    saved_objects = []

    monkeypatch.setattr(harvester, "_load_capabilities", lambda job, conf: SAMPLE_WMS)
    monkeypatch.setattr(
        harvester,
        "_load_wfs_capabilities",
        lambda job, conf: SAMPLE_PREFIXED_WFS,
    )
    monkeypatch.setattr(harvester, "_existing_guid_to_package_id", lambda job: {})
    monkeypatch.setattr(harvester, "_mark_datasets_for_deletion", lambda guids, job: [])

    def fake_harvest_object(**kwargs):
        obj = Mock()
        obj.id = "object-%d" % (len(saved_objects) + 1)
        obj.kwargs = kwargs
        obj.save.side_effect = lambda: saved_objects.append(obj)
        return obj

    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.HarvestObject",
        fake_harvest_object,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.parse_wms_capabilities",
        lambda content: {
            "service_title": "Sample WMS",
            "layers": [
                {
                    "name": "corine2018",
                    "title": "Κάλυψη γης",
                    "abstract": "",
                    "keywords": [],
                    "crs": [],
                    "bbox": None,
                    "legend_url": "",
                },
                {
                    "name": "wms_only_layer",
                    "title": "WMS only layer",
                    "abstract": "",
                    "keywords": [],
                    "crs": [],
                    "bbox": None,
                    "legend_url": "",
                },
            ],
        },
    )

    object_ids = harvester.gather_stage(harvest_job)

    assert object_ids == ["object-1"]
    assert len(saved_objects) == 1
    assert saved_objects[0].kwargs["guid"] == "gis-prefix-corine2018"
    payload = json.loads(saved_objects[0].kwargs["content"])
    assert payload["wfs"]["layer_available"] is True
    assert payload["wfs"]["feature_type_name"] == "ms:corine2018"


def test_gather_stage_includes_only_layers_missing_from_wfs_capabilities(monkeypatch):
    config = {
        "dataset_name_prefix_from_layer_name": "gis-prefix-",
        "include_only_datasets_when_layer_missing_from_wfs_capabilities": True,
        "wfs_capabilities_file": "/tmp/wfs.xml",
    }
    harvest_job = SimpleNamespace(
        source=SimpleNamespace(
            id="source-id",
            url="https://gis.crete.gov.gr/geoserver/wms?service=WMS",
            config=json.dumps(config),
        ),
    )
    harvester = WmsCapabilitiesHarvester()
    saved_objects = []

    monkeypatch.setattr(harvester, "_load_capabilities", lambda job, conf: SAMPLE_WMS)
    monkeypatch.setattr(harvester, "_load_wfs_capabilities", lambda job, conf: SAMPLE_WFS)
    monkeypatch.setattr(harvester, "_existing_guid_to_package_id", lambda job: {})
    monkeypatch.setattr(harvester, "_mark_datasets_for_deletion", lambda guids, job: [])

    def fake_harvest_object(**kwargs):
        obj = Mock()
        obj.id = "object-%d" % (len(saved_objects) + 1)
        obj.kwargs = kwargs
        obj.save.side_effect = lambda: saved_objects.append(obj)
        return obj

    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.HarvestObject",
        fake_harvest_object,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.parse_wms_capabilities",
        lambda content: {
            "service_title": "Sample WMS",
            "layers": [
                parse_wms_capabilities(SAMPLE_WMS)["layers"][0],
                {
                    "name": "gisvec:wms_only_layer",
                    "title": "WMS only layer",
                    "abstract": "",
                    "keywords": [],
                    "crs": [],
                    "bbox": None,
                    "legend_url": "",
                },
            ],
        },
    )

    object_ids = harvester.gather_stage(harvest_job)

    assert object_ids == ["object-1"]
    assert len(saved_objects) == 1
    assert saved_objects[0].kwargs["guid"] == "gis-prefix-gisvec-wms_only_layer"


def test_gather_stage_includes_only_layers_missing_from_prefixed_wfs(
    monkeypatch,
):
    config = {
        "dataset_name_prefix_from_layer_name": "gis-prefix-",
        "include_only_datasets_when_layer_missing_from_wfs_capabilities": True,
        "wfs_capabilities_file": "/tmp/wfs.xml",
        "wfs_layer_name_prefix": "ms:",
    }
    harvest_job = SimpleNamespace(
        source=SimpleNamespace(
            id="source-id",
            url="https://example.test/mapserver/mapserv?service=WMS",
            config=json.dumps(config),
        ),
    )
    harvester = WmsCapabilitiesHarvester()
    saved_objects = []

    monkeypatch.setattr(harvester, "_load_capabilities", lambda job, conf: SAMPLE_WMS)
    monkeypatch.setattr(
        harvester,
        "_load_wfs_capabilities",
        lambda job, conf: SAMPLE_PREFIXED_WFS,
    )
    monkeypatch.setattr(harvester, "_existing_guid_to_package_id", lambda job: {})
    monkeypatch.setattr(harvester, "_mark_datasets_for_deletion", lambda guids, job: [])

    def fake_harvest_object(**kwargs):
        obj = Mock()
        obj.id = "object-%d" % (len(saved_objects) + 1)
        obj.kwargs = kwargs
        obj.save.side_effect = lambda: saved_objects.append(obj)
        return obj

    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.HarvestObject",
        fake_harvest_object,
    )
    monkeypatch.setattr(
        "ckanext.data_gov_gr.harvesters.wms_harvester.parse_wms_capabilities",
        lambda content: {
            "service_title": "Sample WMS",
            "layers": [
                {
                    "name": "corine2018",
                    "title": "Κάλυψη γης",
                    "abstract": "",
                    "keywords": [],
                    "crs": [],
                    "bbox": None,
                    "legend_url": "",
                },
                {
                    "name": "wms_only_layer",
                    "title": "WMS only layer",
                    "abstract": "",
                    "keywords": [],
                    "crs": [],
                    "bbox": None,
                    "legend_url": "",
                },
            ],
        },
    )

    object_ids = harvester.gather_stage(harvest_job)

    assert object_ids == ["object-1"]
    assert len(saved_objects) == 1
    assert saved_objects[0].kwargs["guid"] == "gis-prefix-wms_only_layer"


def test_gather_stage_aborts_wfs_filter_when_capabilities_unavailable(monkeypatch):
    config = {
        "skip_dataset_when_layer_missing_from_wfs_capabilities": True,
        "wfs_capabilities_file": "/tmp/missing-wfs.xml",
    }
    harvest_job = SimpleNamespace(
        source=SimpleNamespace(
            id="source-id",
            url="https://gis.crete.gov.gr/geoserver/wms?service=WMS",
            config=json.dumps(config),
        ),
    )
    harvester = WmsCapabilitiesHarvester()

    monkeypatch.setattr(harvester, "_load_capabilities", lambda job, conf: SAMPLE_WMS)
    monkeypatch.setattr(harvester, "_load_wfs_capabilities", lambda job, conf: None)
    monkeypatch.setattr(
        harvester,
        "_existing_guid_to_package_id",
        lambda job: (_ for _ in ()).throw(AssertionError("should not query existing")),
    )

    assert harvester.gather_stage(harvest_job) == []
