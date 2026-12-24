import json
from types import SimpleNamespace

import pytest
from lxml import etree

from ckanext.data_gov_gr.logic import harvest_mapping
from ckanext.data_gov_gr.logic.harvest_mapping import (
    apply_dataset_name_from_file_identifier,
    apply_default_dataset_fields_from_config,
    apply_default_resource_fields_from_config,
    apply_landing_page_from_file_identifier,
    apply_resource_access_url_from_url,
    apply_resource_description_from_name,
    apply_resource_mimetype_from_distribution_format,
    apply_resource_rights_from_iso_use_constraints,
    apply_resource_format_from_iso19139,
    extract_distribution_format_iana_mimetype,
    extract_layer_name_from_dataset_identifiers,
    insert_configured_wms_wfs_capabilities_resources,
    preserve_resource_ids_by_url,
    prepend_configured_wms_layer_resource,
    prepend_wms_preview_resource_from_online_resource,
    prepend_wms_preview_resources_from_wms_online_resources,
    should_skip_data_service_package,
    should_skip_dataset_when_title_matches_layer_name,
    should_skip_dataset_with_uuid_like_layer_identifier,
)


def _xml_with_identifiers(*identifiers, file_identifier=None):
    identifier_xml = "\n".join(
        f"""
        <gmd:identifier>
          <gmd:RS_Identifier>
            <gmd:code>
              <gco:CharacterString>{identifier}</gco:CharacterString>
            </gmd:code>
          </gmd:RS_Identifier>
        </gmd:identifier>
        """
        for identifier in identifiers
    )
    file_identifier_xml = ""
    if file_identifier:
        file_identifier_xml = f"""
        <gmd:fileIdentifier>
          <gco:CharacterString>{file_identifier}</gco:CharacterString>
        </gmd:fileIdentifier>
        """

    return etree.fromstring(f"""
    <gmd:MD_Metadata
        xmlns:gmd="http://www.isotc211.org/2005/gmd"
        xmlns:gco="http://www.isotc211.org/2005/gco">
      {file_identifier_xml}
      <gmd:identificationInfo>
        <gmd:MD_DataIdentification>
          <gmd:citation>
            <gmd:CI_Citation>
              {identifier_xml}
            </gmd:CI_Citation>
          </gmd:citation>
        </gmd:MD_DataIdentification>
      </gmd:identificationInfo>
    </gmd:MD_Metadata>
    """)


def _harvest_object_with_config(config):
    return SimpleNamespace(source=SimpleNamespace(config=json.dumps(config)))


def _harvest_object_with_config_and_existing_resources(config, resources):
    return SimpleNamespace(
        source=SimpleNamespace(config=json.dumps(config)),
        existing_resources=resources,
    )


def _harvest_object_with_job_source_config(config):
    return SimpleNamespace(job=SimpleNamespace(source=SimpleNamespace(
        config=json.dumps(config)
    )))


def _xml_with_online_resource(name, url, protocol=None):
    protocol_xml = ""
    if protocol:
        protocol_xml = f"""
        <gmd:protocol>
          <gco:CharacterString>{protocol}</gco:CharacterString>
        </gmd:protocol>
        """

    return etree.fromstring(f"""
    <gmd:MD_Metadata
        xmlns:gmd="http://www.isotc211.org/2005/gmd"
        xmlns:gco="http://www.isotc211.org/2005/gco">
      <gmd:identificationInfo>
        <gmd:MD_DataIdentification>
          <gmd:citation>
            <gmd:CI_Citation>
              <gmd:onLine>
                <gmd:CI_OnlineResource>
                  <gmd:linkage>
                    <gmd:URL>{url}</gmd:URL>
                  </gmd:linkage>
                  <gmd:name>
                    <gco:CharacterString>{name}</gco:CharacterString>
                  </gmd:name>
                  {protocol_xml}
                </gmd:CI_OnlineResource>
              </gmd:onLine>
            </gmd:CI_Citation>
          </gmd:citation>
        </gmd:MD_DataIdentification>
      </gmd:identificationInfo>
    </gmd:MD_Metadata>
    """)


def _xml_with_online_resources(*resources):
    resources_xml = "\n".join(
        f"""
        <gmd:onLine>
          <gmd:CI_OnlineResource>
            <gmd:linkage>
              <gmd:URL>{resource.get("url", "")}</gmd:URL>
            </gmd:linkage>
            <gmd:protocol>
              <gco:CharacterString>{resource.get("protocol", "")}</gco:CharacterString>
            </gmd:protocol>
            <gmd:name>
              <gco:CharacterString>{resource.get("name", "")}</gco:CharacterString>
            </gmd:name>
          </gmd:CI_OnlineResource>
        </gmd:onLine>
        """
        for resource in resources
    )

    return etree.fromstring(f"""
    <gmd:MD_Metadata
        xmlns:gmd="http://www.isotc211.org/2005/gmd"
        xmlns:gco="http://www.isotc211.org/2005/gco">
      <gmd:distributionInfo>
        <gmd:MD_Distribution>
          <gmd:transferOptions>
            <gmd:MD_DigitalTransferOptions>
              {resources_xml}
            </gmd:MD_DigitalTransferOptions>
          </gmd:transferOptions>
        </gmd:MD_Distribution>
      </gmd:distributionInfo>
    </gmd:MD_Metadata>
    """)


def _xml_with_distribution_format(format_name):
    return etree.fromstring(f"""
    <gmd:MD_Metadata
        xmlns:gmd="http://www.isotc211.org/2005/gmd"
        xmlns:gco="http://www.isotc211.org/2005/gco">
      <gmd:distributionInfo>
        <gmd:MD_Distribution>
          <gmd:distributionFormat>
            <gmd:MD_Format>
              <gmd:name>
                <gco:CharacterString>{format_name}</gco:CharacterString>
              </gmd:name>
              <gmd:version gco:nilReason="inapplicable"/>
            </gmd:MD_Format>
          </gmd:distributionFormat>
        </gmd:MD_Distribution>
      </gmd:distributionInfo>
    </gmd:MD_Metadata>
    """)


def _xml_with_constraints(constraints_xml):
    return etree.fromstring(f"""
    <gmd:MD_Metadata
        xmlns:gmd="http://www.isotc211.org/2005/gmd"
        xmlns:gco="http://www.isotc211.org/2005/gco"
        xmlns:gmx="http://www.isotc211.org/2005/gmx"
        xmlns:xlink="http://www.w3.org/1999/xlink">
      <gmd:identificationInfo>
        <gmd:MD_DataIdentification>
          {constraints_xml}
        </gmd:MD_DataIdentification>
      </gmd:identificationInfo>
    </gmd:MD_Metadata>
    """)


def test_extract_layer_name_skips_metadata_uuid():
    xml_tree = _xml_with_identifiers(
        "m56bdeb32-8855-11ee-b9d1-0242ac120002",
        "v_pol_diat",
    )

    assert extract_layer_name_from_dataset_identifiers(xml_tree) == "v_pol_diat"


def test_extract_layer_name_uses_identifier_not_title_style_name():
    xml_tree = _xml_with_identifiers(
        "dbc8212ee-c3be-11f0-8de9-0242ac120002",
        "aod_ras_080201FS000523_1977E",
    )

    assert (
        extract_layer_name_from_dataset_identifiers(xml_tree)
        == "aod_ras_080201FS000523_1977E"
    )


def test_should_skip_dataset_with_uuid_like_layer_identifier_requires_config():
    xml_tree = _xml_with_identifiers(
        "m7614f0c-828c-459b-9534-e8be0d870cb5",
    )
    harvest_object = _harvest_object_with_config({})

    assert (
        should_skip_dataset_with_uuid_like_layer_identifier(
            xml_tree,
            harvest_object,
        )
        is False
    )


def test_should_skip_dataset_with_uuid_like_layer_identifier_requires_layer_base_url():
    xml_tree = _xml_with_identifiers(
        "m7614f0c-828c-459b-9534-e8be0d870cb5",
    )
    harvest_object = _harvest_object_with_config({
        "skip_dataset_when_no_non_uuid_layer_identifier": True,
    })

    assert (
        should_skip_dataset_with_uuid_like_layer_identifier(
            xml_tree,
            harvest_object,
        )
        is False
    )


def test_should_skip_dataset_with_uuid_like_layer_identifier_skips_short_prefixed_uuid():
    xml_tree = _xml_with_identifiers(
        "m7614f0c-828c-459b-9534-e8be0d870cb5",
    )
    harvest_object = _harvest_object_with_config({
        "skip_dataset_when_no_non_uuid_layer_identifier": True,
        "layer_resource_base_url": "https://gis.crete.gov.gr/geoserver/wms#",
    })

    assert (
        should_skip_dataset_with_uuid_like_layer_identifier(
            xml_tree,
            harvest_object,
        )
        is True
    )


def test_should_skip_dataset_with_uuid_like_layer_identifier_keeps_real_layer_name():
    xml_tree = _xml_with_identifiers(
        "m7614f0c-828c-459b-9534-e8be0d870cb5",
        "geonode:roads_DNR",
    )
    harvest_object = _harvest_object_with_config({
        "skip_dataset_when_no_non_uuid_layer_identifier": True,
        "layer_resource_base_url": "https://gis.crete.gov.gr/geoserver/wms#",
    })

    assert (
        should_skip_dataset_with_uuid_like_layer_identifier(
            xml_tree,
            harvest_object,
        )
        is False
    )


def test_should_skip_data_service_package_requires_config():
    package_dict = {"type": "data-service"}
    harvest_object = _harvest_object_with_config({})

    assert should_skip_data_service_package(package_dict, harvest_object) is False


def test_should_skip_data_service_package_keeps_dataset_package():
    package_dict = {"type": "dataset"}
    harvest_object = _harvest_object_with_config({
        "skip_data_service_records": True,
    })

    assert should_skip_data_service_package(package_dict, harvest_object) is False


def test_should_skip_data_service_package_skips_data_service_package():
    package_dict = {"type": "data-service"}
    harvest_object = _harvest_object_with_config({
        "skip_data_service_records": True,
    })

    assert should_skip_data_service_package(package_dict, harvest_object) is True


def test_should_skip_dataset_when_title_matches_layer_name_requires_config():
    xml_tree = _xml_with_identifiers("geonode:roads_DNR")
    package_dict = {"title": "roads_DNR"}
    harvest_object = _harvest_object_with_config({
        "layer_resource_base_url": "https://gis.crete.gov.gr/geoserver/wms#",
    })

    assert (
        should_skip_dataset_when_title_matches_layer_name(
            package_dict,
            xml_tree,
            harvest_object,
        )
        is False
    )


def test_should_skip_dataset_when_title_matches_layer_name_requires_layer_base_url():
    xml_tree = _xml_with_identifiers("geonode:roads_DNR")
    package_dict = {"title": "roads_DNR"}
    harvest_object = _harvest_object_with_config({
        "skip_dataset_when_title_matches_layer_name": True,
    })

    assert (
        should_skip_dataset_when_title_matches_layer_name(
            package_dict,
            xml_tree,
            harvest_object,
        )
        is False
    )


def test_should_skip_dataset_when_title_matches_full_layer_name():
    xml_tree = _xml_with_identifiers("geonode:roads_DNR")
    package_dict = {"title": "geonode:roads_DNR"}
    harvest_object = _harvest_object_with_config({
        "skip_dataset_when_title_matches_layer_name": True,
        "layer_resource_base_url": "https://gis.crete.gov.gr/geoserver/wms#",
    })

    assert (
        should_skip_dataset_when_title_matches_layer_name(
            package_dict,
            xml_tree,
            harvest_object,
        )
        is True
    )


def test_should_skip_dataset_when_title_matches_local_layer_name():
    xml_tree = _xml_with_identifiers("geonode:roads_DNR")
    package_dict = {"title": " roads_DNR "}
    harvest_object = _harvest_object_with_config({
        "skip_dataset_when_title_matches_layer_name": True,
        "layer_resource_base_url": "https://gis.crete.gov.gr/geoserver/wms#",
    })

    assert (
        should_skip_dataset_when_title_matches_layer_name(
            package_dict,
            xml_tree,
            harvest_object,
        )
        is True
    )


def test_should_skip_dataset_when_title_matches_layer_name_with_dash_separator():
    xml_tree = _xml_with_identifiers("rym_pireaus:rym_ras_010490FS000349_1932E")
    package_dict = {"title": "rym_ras_010490FS000349-1932E"}
    harvest_object = _harvest_object_with_config({
        "skip_dataset_when_title_matches_layer_name": True,
        "layer_resource_base_url": "https://gis.crete.gov.gr/geoserver/wms#",
    })

    assert (
        should_skip_dataset_when_title_matches_layer_name(
            package_dict,
            xml_tree,
            harvest_object,
        )
        is True
    )


def test_should_skip_dataset_when_title_matches_translated_layer_name():
    xml_tree = _xml_with_identifiers("geonode:roads_DNR")
    package_dict = {
        "title_translated": {
            "el": "roads_DNR",
            "en": "Road network",
        },
    }
    harvest_object = _harvest_object_with_config({
        "skip_dataset_when_title_matches_layer_name": True,
        "layer_resource_base_url": "https://gis.crete.gov.gr/geoserver/wms#",
    })

    assert (
        should_skip_dataset_when_title_matches_layer_name(
            package_dict,
            xml_tree,
            harvest_object,
        )
        is True
    )


def test_should_skip_dataset_when_title_matches_layer_name_keeps_descriptive_title():
    xml_tree = _xml_with_identifiers("geonode:roads_DNR")
    package_dict = {"title": "Οδικό δίκτυο"}
    harvest_object = _harvest_object_with_config({
        "skip_dataset_when_title_matches_layer_name": True,
        "layer_resource_base_url": "https://gis.crete.gov.gr/geoserver/wms#",
    })

    assert (
        should_skip_dataset_when_title_matches_layer_name(
            package_dict,
            xml_tree,
            harvest_object,
        )
        is False
    )


def test_prepend_configured_wms_layer_resource_adds_first_resource():
    xml_tree = _xml_with_identifiers(
        "mbc81cc1c-c3be-11f0-8de9-0242ac120002",
        "oiktr_ras_010985FS000410_1982E",
    )
    package_dict = {
        "resources": [{
            "name": "existing",
            "url": "https://example/download.csv",
            "format": "CSV",
        }]
    }
    harvest_object = _harvest_object_with_config({
        "layer_resource_base_url": (
            "https://example/geoserver/wms?service=WMS&request=GetMap&layers=workspace:"
        )
    })

    prepend_configured_wms_layer_resource(package_dict, xml_tree, harvest_object)

    assert package_dict["resources"][0] == {
        "name": "oiktr_ras_010985FS000410_1982E",
        "name_translated": {
            "el": "oiktr_ras_010985FS000410_1982E",
            "en": "oiktr_ras_010985FS000410_1982E",
        },
        "description_translated": {
            "el": (
                "Προεπισκόπηση συνόλου δεδομένων - "
                "oiktr_ras_010985FS000410_1982E"
            ),
            "en": (
                "Προεπισκόπηση συνόλου δεδομένων - "
                "oiktr_ras_010985FS000410_1982E"
            ),
        },
        "url": (
            "https://example/geoserver/wms?service=WMS&request=GetMap"
            "&layers=workspace:oiktr_ras_010985FS000410_1982E"
        ),
        "format": "WMS",
    }


def test_prepend_configured_wms_layer_resource_moves_duplicate_to_first():
    xml_tree = _xml_with_identifiers(
        "mbc81cc1c-c3be-11f0-8de9-0242ac120002",
        "oiktr_ras_010985FS000410_1982E",
    )
    wms_url = (
        "https://example/geoserver/wms?service=WMS&request=GetMap"
        "&layers=workspace:oiktr_ras_010985FS000410_1982E"
    )
    package_dict = {
        "resources": [
            {"name": "existing", "url": "https://example/download.csv"},
            {"name": "old wms", "url": wms_url},
        ]
    }
    harvest_object = _harvest_object_with_config({
        "layer_resource_base_url": (
            "https://example/geoserver/wms?service=WMS&request=GetMap&layers=workspace:"
        )
    })

    prepend_configured_wms_layer_resource(package_dict, xml_tree, harvest_object)

    assert len(package_dict["resources"]) == 2
    assert package_dict["resources"][0]["url"] == wms_url
    assert package_dict["resources"][0]["format"] == "WMS"
    assert package_dict["resources"][0]["name_translated"] == {
        "el": "oiktr_ras_010985FS000410_1982E",
        "en": "oiktr_ras_010985FS000410_1982E",
    }
    assert package_dict["resources"][0]["description_translated"] == {
        "el": "Προεπισκόπηση συνόλου δεδομένων - oiktr_ras_010985FS000410_1982E",
        "en": "Προεπισκόπηση συνόλου δεδομένων - oiktr_ras_010985FS000410_1982E",
    }


def test_prepend_configured_wms_layer_resource_preserves_existing_resource_id():
    xml_tree = _xml_with_identifiers(
        "mbc81cc1c-c3be-11f0-8de9-0242ac120002",
        "oiktr_ras_010985FS000410_1982E",
    )
    wms_url = (
        "https://example/geoserver/wms?service=WMS&request=GetMap"
        "&layers=workspace:oiktr_ras_010985FS000410_1982E"
    )
    package_dict = {"resources": []}
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {
            "layer_resource_base_url": (
                "https://example/geoserver/wms?service=WMS&request=GetMap&layers=workspace:"
            )
        },
        [
            SimpleNamespace(id="existing-resource-id", url=wms_url, state="active"),
        ],
    )

    prepend_configured_wms_layer_resource(package_dict, xml_tree, harvest_object)

    assert package_dict["resources"][0]["id"] == "existing-resource-id"
    assert package_dict["resources"][0]["url"] == wms_url


def test_prepend_configured_wms_layer_resource_sets_id_on_duplicate_without_id():
    xml_tree = _xml_with_identifiers(
        "mbc81cc1c-c3be-11f0-8de9-0242ac120002",
        "oiktr_ras_010985FS000410_1982E",
    )
    wms_url = (
        "https://example/geoserver/wms?service=WMS&request=GetMap"
        "&layers=workspace:oiktr_ras_010985FS000410_1982E"
    )
    package_dict = {"resources": [{"name": "wms", "url": wms_url}]}
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {
            "layer_resource_base_url": (
                "https://example/geoserver/wms?service=WMS&request=GetMap&layers=workspace:"
            )
        },
        [
            {"id": "existing-resource-id", "url": wms_url, "state": "active"},
        ],
    )

    prepend_configured_wms_layer_resource(package_dict, xml_tree, harvest_object)

    assert len(package_dict["resources"]) == 1
    assert package_dict["resources"][0]["id"] == "existing-resource-id"


def test_prepend_configured_wms_layer_resource_requires_config():
    xml_tree = _xml_with_identifiers(
        "mbc81cc1c-c3be-11f0-8de9-0242ac120002",
        "oiktr_ras_010985FS000410_1982E",
    )
    package_dict = {"resources": []}
    harvest_object = _harvest_object_with_config({})

    prepend_configured_wms_layer_resource(package_dict, xml_tree, harvest_object)

    assert package_dict["resources"] == []


def test_prepend_configured_wms_layer_resource_skips_data_service():
    xml_tree = _xml_with_identifiers("NZ.Flood")
    package_dict = {"type": "data-service", "resources": []}
    harvest_object = _harvest_object_with_config({
        "layer_resource_base_url": "http://geoportal.ypen.gr/geoserver/wms#",
    })

    prepend_configured_wms_layer_resource(package_dict, xml_tree, harvest_object)

    assert package_dict["resources"] == []


def test_insert_configured_wms_wfs_capabilities_resources_adds_second_and_third():
    xml_tree = _xml_with_identifiers(
        "mbc81cc1c-c3be-11f0-8de9-0242ac120002",
        "oiktr_ras_010985FS000410_1982E",
    )
    package_dict = {
        "resources": [{
            "name": "preview",
            "url": (
                "https://example/geoserver/wms#"
                "oiktr_ras_010985FS000410_1982E"
            ),
            "format": "WMS",
        }]
    }
    harvest_object = _harvest_object_with_config({
        "wms_capabilities_url": (
            "https://example/geoserver/wms?service=WMS"
            "&request=GetCapabilities&version=1.3.0"
        ),
        "wfs_capabilities_url": (
            "https://example/geoserver/wfs?service=WFS"
            "&request=GetCapabilities&version=2.0.0"
        ),
    })

    insert_configured_wms_wfs_capabilities_resources(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert [resource["format"] for resource in package_dict["resources"]] == [
        "WMS",
        "XML",
        "XML",
    ]
    assert package_dict["resources"][1]["url"] == (
        "https://example/geoserver/wms?service=WMS"
        "&request=GetCapabilities&version=1.3.0"
    )
    assert package_dict["resources"][1]["resource_locator_protocol"] == "OGC:WMS"
    assert package_dict["resources"][1]["access_url"] == package_dict["resources"][1]["url"]
    assert package_dict["resources"][1]["download_url"] == package_dict["resources"][1]["url"]
    assert package_dict["resources"][1]["mimetype"] == (
        "https://www.iana.org/assignments/media-types/application/xml"
    )
    assert package_dict["resources"][1]["name"] == "oiktr_ras_010985FS000410_1982E"
    assert package_dict["resources"][2]["url"] == (
        "https://example/geoserver/wfs?service=WFS"
        "&request=GetCapabilities&version=2.0.0"
    )
    assert package_dict["resources"][2]["resource_locator_protocol"] == "OGC:WFS"
    assert package_dict["resources"][2]["access_url"] == package_dict["resources"][2]["url"]
    assert package_dict["resources"][2]["download_url"] == package_dict["resources"][2]["url"]
    assert package_dict["resources"][2]["mimetype"] == (
        "https://www.iana.org/assignments/media-types/application/xml"
    )


def test_insert_configured_wms_wfs_capabilities_resources_moves_duplicates():
    xml_tree = _xml_with_identifiers("geonode:roads_DNR")
    wms_capabilities_url = "https://example/geoserver/wms?service=WMS"
    wfs_capabilities_url = "https://example/geoserver/wfs?service=WFS"
    package_dict = {
        "resources": [
            {"name": "preview", "url": "https://example/geoserver/wms#geonode:roads_DNR"},
            {"name": "csv", "url": "https://example/download.csv"},
            {"name": "old wfs", "url": wfs_capabilities_url},
            {"name": "old wms", "url": wms_capabilities_url},
        ]
    }
    harvest_object = _harvest_object_with_config({
        "wms_capabilities_url": wms_capabilities_url,
        "wfs_capabilities_url": wfs_capabilities_url,
    })

    insert_configured_wms_wfs_capabilities_resources(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert len(package_dict["resources"]) == 4
    assert package_dict["resources"][0]["name"] == "preview"
    assert package_dict["resources"][1]["url"] == wms_capabilities_url
    assert package_dict["resources"][1]["format"] == "XML"
    assert package_dict["resources"][2]["url"] == wfs_capabilities_url
    assert package_dict["resources"][2]["format"] == "XML"
    assert package_dict["resources"][3]["name"] == "csv"


def test_insert_configured_wms_wfs_capabilities_resources_preserves_existing_id():
    xml_tree = _xml_with_identifiers("geonode:roads_DNR")
    wms_capabilities_url = "https://example/geoserver/wms?service=WMS"
    package_dict = {"resources": []}
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {"wms_capabilities_url": wms_capabilities_url},
        [
            {
                "id": "existing-wms-capabilities-id",
                "url": wms_capabilities_url,
                "state": "active",
            },
        ],
    )

    insert_configured_wms_wfs_capabilities_resources(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"][0]["id"] == "existing-wms-capabilities-id"


def test_insert_configured_wms_wfs_capabilities_resources_requires_layer_name():
    xml_tree = _xml_with_identifiers("m7614f0c-828c-459b-9534-e8be0d870cb5")
    package_dict = {"resources": []}
    harvest_object = _harvest_object_with_config({
        "wms_capabilities_url": "https://example/geoserver/wms?service=WMS",
    })

    insert_configured_wms_wfs_capabilities_resources(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"] == []


def test_insert_configured_wms_wfs_capabilities_resources_skips_data_service():
    xml_tree = _xml_with_identifiers("NZ.Flood")
    package_dict = {"type": "data-service", "resources": []}
    harvest_object = _harvest_object_with_config({
        "wms_capabilities_url": (
            "http://geoportal.ypen.gr/geoserver/wms"
            "?service=WMS&request=GetCapabilities"
        ),
        "wfs_capabilities_url": (
            "http://geoportal.ypen.gr/geoserver/wfs"
            "?service=WFS&request=GetCapabilities"
        ),
    })

    insert_configured_wms_wfs_capabilities_resources(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"] == []


def test_prepend_wms_preview_resource_from_online_resource_adds_first_resource():
    xml_tree = _xml_with_online_resources({
        "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
        "protocol": "OGC:WMS",
        "name": "geonode:roads_DNR",
    })
    package_dict = {
        "resources": [{
            "name": "source wms",
            "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
            "format": "WMS",
        }]
    }
    harvest_object = _harvest_object_with_config({
        "wms_preview_from_online_resource": True,
        "wms_preview_base_url": (
            "https://gis.nikaia-rentis.gov.gr/geoserver/wms#"
        ),
    })

    prepend_wms_preview_resource_from_online_resource(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"][0] == {
        "name": "geonode:roads_DNR",
        "name_translated": {
            "el": "geonode:roads_DNR",
            "en": "geonode:roads_DNR",
        },
        "description_translated": {
            "el": "Προεπισκόπηση συνόλου δεδομένων - geonode:roads_DNR",
            "en": "Προεπισκόπηση συνόλου δεδομένων - geonode:roads_DNR",
        },
        "url": (
            "https://gis.nikaia-rentis.gov.gr/geoserver/wms#"
            "geonode:roads_DNR"
        ),
        "format": "WMS",
    }


def test_prepend_wms_preview_resource_from_online_resource_uses_first_wms_only():
    xml_tree = _xml_with_online_resources(
        {
            "url": "https://example/geoserver/wfs",
            "protocol": "OGC:WFS",
            "name": "geonode:not_used",
        },
        {
            "url": "https://example/geoserver/ows",
            "protocol": "OGC:WMS",
            "name": "geonode:first_wms",
        },
        {
            "url": "https://example/geoserver/ows",
            "protocol": "OGC:WMS",
            "name": "geonode:second_wms",
        },
    )
    package_dict = {"resources": []}
    harvest_object = _harvest_object_with_config({
        "wms_preview_from_online_resource": True,
        "wms_preview_base_url": "https://example/geoserver/wms#",
    })

    prepend_wms_preview_resource_from_online_resource(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert len(package_dict["resources"]) == 1
    assert package_dict["resources"][0]["url"] == (
        "https://example/geoserver/wms#geonode:first_wms"
    )


def test_prepend_wms_preview_resource_from_online_resource_moves_duplicate_to_first():
    xml_tree = _xml_with_online_resources({
        "url": "https://example/geoserver/ows",
        "protocol": "OGC:WMS",
        "name": "geonode:roads_DNR",
    })
    wms_url = "https://example/geoserver/wms#geonode:roads_DNR"
    package_dict = {
        "resources": [
            {"name": "existing", "url": "https://example/download.csv"},
            {"name": "old wms", "url": wms_url},
        ]
    }
    harvest_object = _harvest_object_with_config({
        "wms_preview_from_online_resource": True,
        "wms_preview_base_url": "https://example/geoserver/wms#",
    })

    prepend_wms_preview_resource_from_online_resource(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert len(package_dict["resources"]) == 2
    assert package_dict["resources"][0]["url"] == wms_url
    assert package_dict["resources"][0]["format"] == "WMS"


def test_prepend_wms_preview_resource_from_online_resource_preserves_existing_id():
    xml_tree = _xml_with_online_resources({
        "url": "https://example/geoserver/ows",
        "protocol": "OGC:WMS",
        "name": "geonode:roads_DNR",
    })
    wms_url = "https://example/geoserver/wms#geonode:roads_DNR"
    package_dict = {"resources": []}
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {
            "wms_preview_from_online_resource": True,
            "wms_preview_base_url": "https://example/geoserver/wms#",
        },
        [
            SimpleNamespace(id="existing-resource-id", url=wms_url, state="active"),
        ],
    )

    prepend_wms_preview_resource_from_online_resource(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"][0]["id"] == "existing-resource-id"
    assert package_dict["resources"][0]["url"] == wms_url


def test_prepend_wms_preview_resource_from_online_resource_requires_config():
    xml_tree = _xml_with_online_resources({
        "url": "https://example/geoserver/ows",
        "protocol": "OGC:WMS",
        "name": "geonode:roads_DNR",
    })
    package_dict = {"resources": []}
    harvest_object = _harvest_object_with_config({})

    prepend_wms_preview_resource_from_online_resource(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"] == []


def test_prepend_wms_preview_resource_from_online_resource_skips_data_service():
    xml_tree = _xml_with_online_resources({
        "url": "http://geoportal.ypen.gr/geoserver/wms",
        "protocol": "OGC:WMS",
        "name": "NZ.Flood",
    })
    package_dict = {"type": "data-service", "resources": []}
    harvest_object = _harvest_object_with_config({
        "wms_preview_from_online_resource": True,
        "wms_preview_base_url": "http://geoportal.ypen.gr/geoserver/wms#",
    })

    prepend_wms_preview_resource_from_online_resource(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"] == []


def test_prepend_wms_preview_resources_from_wms_online_resources_adds_all_wms_like():
    xml_tree = _xml_with_online_resources(
        {
            "url": "http://geoportal.ypen.gr/geoserver/aqd-wms/ows?service=wms",
            "protocol": "OGC:WMS-1.3.0-http-get-map",
            "name": "AM.AirQualityManagementZone",
        },
        {
            "url": "http://geoportal.ypen.gr/geoserver/aqd-wms/ows?service=wms",
            "protocol": "OGC:WMS-1.3.0-http-get-map",
            "name": "EF.EnvironmentalMonitoringFacilities",
        },
        {
            "url": "http://geoportal.ypen.gr/geoserver/aqd-wfs/ows?service=wfs",
            "protocol": "OGC:WFS",
            "name": "not-used",
        },
    )
    package_dict = {"resources": [{"name": "csv", "url": "https://example/download.csv"}]}
    harvest_object = _harvest_object_with_config({
        "wms_preview_from_wms_online_resources": True,
        "wms_preview_base_url": "http://geoportal.ypen.gr/geoserver/wms#",
    })

    prepend_wms_preview_resources_from_wms_online_resources(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert [resource["url"] for resource in package_dict["resources"]] == [
        "http://geoportal.ypen.gr/geoserver/wms#AM.AirQualityManagementZone",
        "http://geoportal.ypen.gr/geoserver/wms#EF.EnvironmentalMonitoringFacilities",
        "https://example/download.csv",
    ]
    assert package_dict["resources"][0]["format"] == "WMS"
    assert package_dict["resources"][1]["name"] == "EF.EnvironmentalMonitoringFacilities"


def test_prepend_wms_preview_resources_from_wms_online_resources_deduplicates_layers():
    xml_tree = _xml_with_online_resources(
        {
            "url": "http://geoportal.ypen.gr/geoserver/nid-sw-wms/ows?service=wms",
            "protocol": "OGC:WMS-1.3.0-http-get-map",
            "name": "EF.EnvironmentalMonitoringFacilities",
        },
        {
            "url": "http://geoportal.ypen.gr/geoserver/nid-gw-wms/ows?service=wms",
            "protocol": "OGC:WMS-1.3.0-http-get-map",
            "name": "EF.EnvironmentalMonitoringFacilities",
        },
    )
    package_dict = {"resources": []}
    harvest_object = _harvest_object_with_config({
        "wms_preview_from_wms_online_resources": True,
        "wms_preview_base_url": "http://geoportal.ypen.gr/geoserver/wms#",
    })

    prepend_wms_preview_resources_from_wms_online_resources(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert len(package_dict["resources"]) == 1
    assert package_dict["resources"][0]["url"] == (
        "http://geoportal.ypen.gr/geoserver/wms#"
        "EF.EnvironmentalMonitoringFacilities"
    )


def test_prepend_wms_preview_resources_from_wms_online_resources_preserves_id():
    xml_tree = _xml_with_online_resources({
        "url": "http://geoportal.ypen.gr/geoserver/aqd-wms/ows?service=wms",
        "protocol": "OGC:WMS-1.3.0-http-get-map",
        "name": "AM.AirQualityManagementZone",
    })
    wms_url = "http://geoportal.ypen.gr/geoserver/wms#AM.AirQualityManagementZone"
    package_dict = {"resources": []}
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {
            "wms_preview_from_wms_online_resources": True,
            "wms_preview_base_url": "http://geoportal.ypen.gr/geoserver/wms#",
        },
        [
            SimpleNamespace(id="existing-ypen-wms-id", url=wms_url, state="active"),
        ],
    )

    prepend_wms_preview_resources_from_wms_online_resources(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"][0]["id"] == "existing-ypen-wms-id"


def test_prepend_wms_preview_resources_from_wms_online_resources_requires_config():
    xml_tree = _xml_with_online_resources({
        "url": "http://geoportal.ypen.gr/geoserver/aqd-wms/ows?service=wms",
        "protocol": "OGC:WMS-1.3.0-http-get-map",
        "name": "AM.AirQualityManagementZone",
    })
    package_dict = {"resources": []}
    harvest_object = _harvest_object_with_config({
        "wms_preview_base_url": "http://geoportal.ypen.gr/geoserver/wms#",
    })

    prepend_wms_preview_resources_from_wms_online_resources(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"] == []


def test_prepend_wms_preview_resources_from_wms_online_resources_skips_data_service():
    xml_tree = _xml_with_online_resources({
        "url": "http://geoportal.ypen.gr/geoserver/wms",
        "protocol": "OGC:WMS-1.3.0-http-get-map",
        "name": "NZ.Flood",
    })
    package_dict = {"type": "data-service", "resources": []}
    harvest_object = _harvest_object_with_config({
        "wms_preview_from_wms_online_resources": True,
        "wms_preview_base_url": "http://geoportal.ypen.gr/geoserver/wms#",
    })

    prepend_wms_preview_resources_from_wms_online_resources(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"] == []


def test_preserve_resource_ids_by_url_enabled_by_default():
    package_dict = {
        "resources": [{
            "name": "download",
            "url": "https://example/data.csv",
        }]
    }
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {},
        [
            SimpleNamespace(
                id="existing-resource-id",
                url="https://example/data.csv",
                state="active",
            ),
        ],
    )

    preserve_resource_ids_by_url(package_dict, harvest_object)

    assert package_dict["resources"][0]["id"] == "existing-resource-id"


def test_preserve_resource_ids_by_url_can_be_disabled():
    package_dict = {
        "resources": [{
            "name": "download",
            "url": "https://example/data.csv",
        }]
    }
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {"preserve_resource_ids_by_url": False},
        [
            {
                "id": "existing-resource-id",
                "url": "https://example/data.csv",
                "state": "active",
            },
        ],
    )

    preserve_resource_ids_by_url(package_dict, harvest_object)

    assert "id" not in package_dict["resources"][0]


def test_preserve_resource_ids_by_url_keeps_current_resource_id():
    package_dict = {
        "resources": [{
            "id": "current-resource-id",
            "name": "download",
            "url": "https://example/data.csv",
        }]
    }
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {},
        [
            {
                "id": "existing-resource-id",
                "url": "https://example/data.csv",
                "state": "active",
            },
        ],
    )

    preserve_resource_ids_by_url(package_dict, harvest_object)

    assert package_dict["resources"][0]["id"] == "current-resource-id"


def test_preserve_resource_ids_by_url_ignores_deleted_existing_resource():
    package_dict = {
        "resources": [{
            "name": "download",
            "url": "https://example/data.csv",
        }]
    }
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {},
        [
            {
                "id": "deleted-resource-id",
                "url": "https://example/data.csv",
                "state": "deleted",
            },
        ],
    )

    preserve_resource_ids_by_url(package_dict, harvest_object)

    assert "id" not in package_dict["resources"][0]


def test_preserve_resource_ids_by_url_does_not_reuse_same_id_for_duplicates():
    package_dict = {
        "resources": [
            {
                "name": "download 1",
                "url": "https://example/data.csv",
            },
            {
                "name": "download 2",
                "url": "https://example/data.csv",
            },
        ]
    }
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {},
        [
            {
                "id": "existing-resource-id",
                "url": "https://example/data.csv",
                "state": "active",
            },
        ],
    )

    preserve_resource_ids_by_url(package_dict, harvest_object)

    assert package_dict["resources"][0]["id"] == "existing-resource-id"
    assert "id" not in package_dict["resources"][1]


def test_preserve_resource_ids_by_url_uses_protocol_for_same_url_resources():
    package_dict = {
        "resources": [
            {
                "name": "geonode:paidikoi_stathmoi",
                "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
                "resource_locator_protocol": "OGC:WMS",
            },
            {
                "name": "geonode:paidikoi_stathmoi",
                "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
                "resource_locator_protocol": "OGC:WFS",
            },
        ]
    }
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {},
        [
            {
                "id": "existing-wms-resource-id",
                "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
                "resource_locator_protocol": "OGC:WMS",
                "state": "active",
            },
            {
                "id": "existing-wfs-resource-id",
                "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
                "resource_locator_protocol": "OGC:WFS",
                "state": "active",
            },
        ],
    )

    preserve_resource_ids_by_url(package_dict, harvest_object)

    assert package_dict["resources"][0]["id"] == "existing-wms-resource-id"
    assert package_dict["resources"][1]["id"] == "existing-wfs-resource-id"


def test_preserve_resource_ids_by_url_uses_format_when_existing_protocol_missing():
    package_dict = {
        "resources": [
            {
                "name": "geonode:paidikoi_stathmoi",
                "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
                "resource_locator_protocol": "OGC:WMS",
                "format": "WMS",
            },
            {
                "name": "geonode:paidikoi_stathmoi",
                "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
                "resource_locator_protocol": "OGC:WFS",
                "format": "WFS",
            },
        ]
    }
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {},
        [
            {
                "id": "existing-wms-resource-id",
                "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
                "format": "WMS",
                "state": "active",
            },
            {
                "id": "existing-wfs-resource-id",
                "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
                "format": "WFS",
                "state": "active",
            },
        ],
    )

    preserve_resource_ids_by_url(package_dict, harvest_object)

    assert package_dict["resources"][0]["id"] == "existing-wms-resource-id"
    assert package_dict["resources"][1]["id"] == "existing-wfs-resource-id"


def test_preserve_resource_ids_by_url_skips_ambiguous_same_url_without_protocol():
    package_dict = {
        "resources": [{
            "name": "geonode:paidikoi_stathmoi",
            "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
        }]
    }
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {},
        [
            {
                "id": "existing-wms-resource-id",
                "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
                "resource_locator_protocol": "OGC:WMS",
                "state": "active",
            },
            {
                "id": "existing-wfs-resource-id",
                "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
                "resource_locator_protocol": "OGC:WFS",
                "state": "active",
            },
        ],
    )

    preserve_resource_ids_by_url(package_dict, harvest_object)

    assert "id" not in package_dict["resources"][0]


@pytest.mark.skip(
    reason=(
        "Η διατήρηση του resource ID κατά την αλλαγή HTTP/HTTPS "
        "σε WFS GetFeature URLs δεν υλοποιήθηκε."
    )
)
def test_preserve_resource_ids_by_url_uses_wfs_getfeature_key_when_url_changes():
    package_dict = {
        "resources": [{
            "url": (
                "http://services.heraklion.gr/geoserver/wfs?service=WFS&"
                "version=2.0.0&request=GetFeature&"
                "typeNames=heraklion:roads&outputFormat=application%2Fjson"
            ),
            "format": "GeoJSON",
            "resource_locator_protocol": "OGC:WFS",
        }]
    }
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {},
        [
            {
                "id": "existing-geojson-resource-id",
                "url": (
                    "https://services.heraklion.gr/geoserver/wfs?service=WFS&"
                    "version=2.0.0&request=GetFeature&"
                    "typeNames=heraklion:roads&outputFormat=application%2Fjson"
                ),
                "format": "GeoJSON",
                "resource_locator_protocol": "OGC:WFS",
                "state": "active",
            },
        ],
    )

    preserve_resource_ids_by_url(package_dict, harvest_object)

    assert package_dict["resources"][0]["id"] == "existing-geojson-resource-id"


@pytest.mark.skip(
    reason=(
        "Η αντιστοίχιση πόρων μέσω data_gov_gr_resource_key "
        "δεν υλοποιήθηκε."
    )
)
def test_preserve_resource_ids_by_url_uses_explicit_stable_resource_key():
    package_dict = {
        "resources": [{
            "url": "http://example.test/new.csv",
            "format": "CSV",
            "data_gov_gr_resource_key": "wfs-getfeature:layer:csv:csv",
        }]
    }
    harvest_object = _harvest_object_with_config_and_existing_resources(
        {},
        [
            {
                "id": "existing-csv-resource-id",
                "url": "https://example.test/old.csv",
                "format": "CSV",
                "data_gov_gr_resource_key": "wfs-getfeature:layer:csv:csv",
                "state": "active",
            },
        ],
    )

    preserve_resource_ids_by_url(package_dict, harvest_object)

    assert package_dict["resources"][0]["id"] == "existing-csv-resource-id"


def test_apply_dataset_name_from_file_identifier_requires_config():
    xml_tree = _xml_with_identifiers(
        "v_pol_diat",
        file_identifier="dbc81cc1c-c3be-11f0-8de9-0242ac120002",
    )
    package_dict = {"name": "existing-name"}
    harvest_object = _harvest_object_with_config({})

    apply_dataset_name_from_file_identifier(package_dict, xml_tree, harvest_object)

    assert package_dict["name"] == "existing-name"


def test_apply_dataset_name_from_file_identifier_uses_configured_prefix():
    xml_tree = _xml_with_identifiers(
        "v_pol_diat",
        file_identifier="dbc81cc1c-c3be-11f0-8de9-0242ac120002",
    )
    package_dict = {"name": "existing-name"}
    harvest_object = _harvest_object_with_config({
        "dataset_name_prefix_from_file_identifier": "gis-peiraias-"
    })

    apply_dataset_name_from_file_identifier(package_dict, xml_tree, harvest_object)

    assert (
        package_dict["name"]
        == "gis-peiraias-dbc81cc1c-c3be-11f0-8de9-0242ac120002"
    )


def test_apply_dataset_name_from_file_identifier_uses_default_extras_prefix():
    xml_tree = _xml_with_identifiers(
        "v_pol_diat",
        file_identifier="dbc81cc1c-c3be-11f0-8de9-0242ac120002",
    )
    package_dict = {"name": "existing-name"}
    harvest_object = _harvest_object_with_config({
        "default_extras": {
            "dataset_name_prefix_from_file_identifier": "gis-piraeus-",
        }
    })

    apply_dataset_name_from_file_identifier(package_dict, xml_tree, harvest_object)

    assert (
        package_dict["name"]
        == "gis-piraeus-dbc81cc1c-c3be-11f0-8de9-0242ac120002"
    )


def test_prepend_configured_wms_layer_resource_reads_job_source_config():
    xml_tree = _xml_with_identifiers(
        "mbc81cc1c-c3be-11f0-8de9-0242ac120002",
        "oiktr_ras_010985FS000410_1982E",
    )
    package_dict = {"resources": []}
    harvest_object = _harvest_object_with_job_source_config({
        "layer_resource_base_url": "https://gis.piraeus.gov.gr/geoserver/wms#",
    })

    prepend_configured_wms_layer_resource(package_dict, xml_tree, harvest_object)

    assert package_dict["resources"][0]["url"] == (
        "https://gis.piraeus.gov.gr/geoserver/wms#"
        "oiktr_ras_010985FS000410_1982E"
    )


def test_apply_dataset_name_from_file_identifier_normalizes_ckan_name():
    xml_tree = _xml_with_identifiers(
        "v_pol_diat",
        file_identifier="ABC 123/456",
    )
    package_dict = {"name": "existing-name"}
    harvest_object = _harvest_object_with_config({
        "dataset_name_prefix_from_file_identifier": "GIS Peiraias "
    })

    apply_dataset_name_from_file_identifier(package_dict, xml_tree, harvest_object)

    assert package_dict["name"] == "gis-peiraias-abc-123-456"


def test_apply_landing_page_from_file_identifier_requires_config():
    xml_tree = _xml_with_identifiers(
        "v_pol_diat",
        file_identifier="dbc81cc1c-c3be-11f0-8de9-0242ac120002",
    )
    package_dict = {"landing_page": "https://existing.example/metadata"}
    harvest_object = _harvest_object_with_config({})

    apply_landing_page_from_file_identifier(package_dict, xml_tree, harvest_object)

    assert package_dict["landing_page"] == "https://existing.example/metadata"


def test_apply_landing_page_from_file_identifier_uses_configured_base_url():
    xml_tree = _xml_with_identifiers(
        "v_pol_diat",
        file_identifier="dbc81cc1c-c3be-11f0-8de9-0242ac120002",
    )
    package_dict = {}
    harvest_object = _harvest_object_with_config({
        "landing_page_base_url_from_file_identifier": (
            "https://gis.piraeus.gov.gr/geonetwork/srv/eng/"
            "catalog.search#/metadata/"
        )
    })

    apply_landing_page_from_file_identifier(package_dict, xml_tree, harvest_object)

    assert package_dict["landing_page"] == [
        "https://gis.piraeus.gov.gr/geonetwork/srv/eng/"
        "catalog.search#/metadata/"
        "dbc81cc1c-c3be-11f0-8de9-0242ac120002",
    ]


def test_apply_landing_page_from_file_identifier_overwrites_when_configured():
    xml_tree = _xml_with_identifiers(
        "v_pol_diat",
        file_identifier="dbc81cc1c-c3be-11f0-8de9-0242ac120002",
    )
    package_dict = {"landing_page": "https://existing.example/metadata"}
    harvest_object = _harvest_object_with_config({
        "landing_page_base_url_from_file_identifier": "https://example/metadata/"
    })

    apply_landing_page_from_file_identifier(package_dict, xml_tree, harvest_object)

    assert package_dict["landing_page"] == [
        "https://example/metadata/dbc81cc1c-c3be-11f0-8de9-0242ac120002",
    ]


def test_apply_default_dataset_fields_from_config_sets_default_publisher():
    publisher = [{
        "uri": "https://example.org/org",
        "name": "Υπουργείο Διοικητικής Ανασυγκρότησης",
        "email": "info@example.org",
        "url": "https://example.org",
        "type": "http://purl.org/adms/publishertype/Company",
        "identifier": "org-identifier-001",
    }]
    package_dict = {}
    harvest_object = _harvest_object_with_config({
        "default_dataset_fields": {
            "publisher": publisher,
        },
    })

    apply_default_dataset_fields_from_config(package_dict, harvest_object)

    assert package_dict["publisher"] == publisher


def test_apply_default_dataset_fields_from_config_preserves_existing_publisher():
    default_publisher = [{
        "name": "Default Publisher",
    }]
    existing_publisher = [{
        "name": "Existing Publisher",
    }]
    package_dict = {"publisher": existing_publisher}
    harvest_object = _harvest_object_with_config({
        "default_dataset_fields": {
            "publisher": default_publisher,
        },
    })

    apply_default_dataset_fields_from_config(package_dict, harvest_object)

    assert package_dict["publisher"] == existing_publisher


def test_apply_default_resource_fields_from_config_requires_config():
    package_dict = {"resources": [{"name": "one"}]}
    harvest_object = _harvest_object_with_config({})

    apply_default_resource_fields_from_config(package_dict, harvest_object)

    assert "license" not in package_dict["resources"][0]


def test_apply_default_resource_fields_from_config_sets_license_on_all_resources():
    license_uri = (
        "http://publications.europa.eu/resource/authority/licence/CC_BY_4_0"
    )
    package_dict = {"resources": [{"name": "one"}, {"name": "two"}]}
    harvest_object = _harvest_object_with_config({
        "default_resource_fields": {
            "license": license_uri,
        },
    })

    apply_default_resource_fields_from_config(package_dict, harvest_object)

    assert package_dict["resources"][0]["license"] == license_uri
    assert package_dict["resources"][1]["license"] == license_uri


def test_apply_default_resource_fields_from_config_preserves_existing_value():
    default_license = (
        "http://publications.europa.eu/resource/authority/licence/CC_BY_4_0"
    )
    existing_license = (
        "http://publications.europa.eu/resource/authority/licence/CC0"
    )
    package_dict = {
        "resources": [
            {"name": "one", "license": existing_license},
            {"name": "two", "license": ""},
        ]
    }
    harvest_object = _harvest_object_with_config({
        "default_resource_fields": {
            "license": default_license,
        },
    })

    apply_default_resource_fields_from_config(package_dict, harvest_object)

    assert package_dict["resources"][0]["license"] == existing_license
    assert package_dict["resources"][1]["license"] == default_license


def test_apply_default_resource_fields_from_config_can_override_existing_value():
    default_license = (
        "http://publications.europa.eu/resource/authority/licence/CC_BY_4_0"
    )
    package_dict = {
        "resources": [{
            "name": "one",
            "license": "http://publications.europa.eu/resource/authority/licence/CC0",
        }]
    }
    harvest_object = _harvest_object_with_config({
        "default_resource_fields": {
            "license": default_license,
        },
        "override_default_resource_fields": True,
    })

    apply_default_resource_fields_from_config(package_dict, harvest_object)

    assert package_dict["resources"][0]["license"] == default_license


def test_apply_default_resource_fields_from_config_supports_multiple_fields():
    package_dict = {"resources": [{"name": "one"}]}
    harvest_object = _harvest_object_with_config({
        "default_resource_fields": {
            "license": "http://publications.europa.eu/resource/authority/licence/CC_BY_4_0",
            "rights": "No conditions apply",
        },
    })

    apply_default_resource_fields_from_config(package_dict, harvest_object)

    assert package_dict["resources"][0]["license"] == (
        "http://publications.europa.eu/resource/authority/licence/CC_BY_4_0"
    )
    assert package_dict["resources"][0]["rights"] == "No conditions apply"


def test_apply_default_resource_fields_from_config_ignores_invalid_defaults():
    package_dict = {"resources": [{"name": "one"}]}
    harvest_object = _harvest_object_with_config({
        "default_resource_fields": ["license"],
    })

    apply_default_resource_fields_from_config(package_dict, harvest_object)

    assert package_dict["resources"] == [{"name": "one"}]


def test_apply_resource_rights_from_iso_use_constraints_sets_uri_and_text():
    rights_uri = (
        "http://inspire.ec.europa.eu/metadata-codelist/"
        "ConditionsApplyingToAccessAndUse/noConditionsApply"
    )
    xml_tree = _xml_with_constraints(f"""
      <gmd:resourceConstraints>
        <gmd:MD_LegalConstraints>
          <gmd:useConstraints>
            <gmd:MD_RestrictionCode codeListValue="otherRestrictions"/>
          </gmd:useConstraints>
          <gmd:otherConstraints>
            <gmx:Anchor xlink:href="{rights_uri}">
              No conditions apply to access and use
            </gmx:Anchor>
          </gmd:otherConstraints>
        </gmd:MD_LegalConstraints>
      </gmd:resourceConstraints>
    """)
    package_dict = {"resources": [{"name": "one"}, {"name": "two"}]}
    harvest_object = _harvest_object_with_config({
        "resource_rights_from_use_constraints": True,
    })

    apply_resource_rights_from_iso_use_constraints(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"][0]["rights"] == (
        f"{rights_uri}\n\nNo conditions apply to access and use"
    )
    assert package_dict["resources"][1]["rights"] == (
        f"{rights_uri}\n\nNo conditions apply to access and use"
    )


def test_apply_resource_rights_from_iso_use_constraints_enabled_by_default():
    rights_uri = (
        "http://inspire.ec.europa.eu/metadata-codelist/"
        "ConditionsApplyingToAccessAndUse/noConditionsApply"
    )
    xml_tree = _xml_with_constraints(f"""
      <gmd:resourceConstraints>
        <gmd:MD_LegalConstraints>
          <gmd:useConstraints>
            <gmd:MD_RestrictionCode codeListValue="otherRestrictions"/>
          </gmd:useConstraints>
          <gmd:otherConstraints>
            <gmx:Anchor xlink:href="{rights_uri}">
              No conditions apply to access and use
            </gmx:Anchor>
          </gmd:otherConstraints>
        </gmd:MD_LegalConstraints>
      </gmd:resourceConstraints>
    """)
    package_dict = {"resources": [{"name": "one"}]}
    harvest_object = _harvest_object_with_config({})

    apply_resource_rights_from_iso_use_constraints(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"][0]["rights"] == (
        f"{rights_uri}\n\nNo conditions apply to access and use"
    )


def test_apply_resource_rights_from_iso_use_constraints_can_be_disabled():
    rights_uri = (
        "http://inspire.ec.europa.eu/metadata-codelist/"
        "ConditionsApplyingToAccessAndUse/noConditionsApply"
    )
    xml_tree = _xml_with_constraints(f"""
      <gmd:resourceConstraints>
        <gmd:MD_LegalConstraints>
          <gmd:useConstraints>
            <gmd:MD_RestrictionCode codeListValue="otherRestrictions"/>
          </gmd:useConstraints>
          <gmd:otherConstraints>
            <gmx:Anchor xlink:href="{rights_uri}">
              No conditions apply to access and use
            </gmx:Anchor>
          </gmd:otherConstraints>
        </gmd:MD_LegalConstraints>
      </gmd:resourceConstraints>
    """)
    package_dict = {"resources": [{"name": "one"}]}
    harvest_object = _harvest_object_with_config({
        "resource_rights_from_use_constraints": False,
    })

    apply_resource_rights_from_iso_use_constraints(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert "rights" not in package_dict["resources"][0]


def test_apply_resource_rights_from_iso_use_constraints_preserves_existing_rights():
    rights_uri = (
        "http://inspire.ec.europa.eu/metadata-codelist/"
        "ConditionsApplyingToAccessAndUse/noConditionsApply"
    )
    xml_tree = _xml_with_constraints(f"""
      <gmd:resourceConstraints>
        <gmd:MD_LegalConstraints>
          <gmd:useConstraints>
            <gmd:MD_RestrictionCode codeListValue="otherRestrictions"/>
          </gmd:useConstraints>
          <gmd:otherConstraints>
            <gmx:Anchor xlink:href="{rights_uri}">
              No conditions apply to access and use
            </gmx:Anchor>
          </gmd:otherConstraints>
        </gmd:MD_LegalConstraints>
      </gmd:resourceConstraints>
    """)
    package_dict = {"resources": [{"rights": "Existing rights"}]}
    harvest_object = _harvest_object_with_config({
        "resource_rights_from_use_constraints": True,
    })

    apply_resource_rights_from_iso_use_constraints(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"][0]["rights"] == "Existing rights"


def test_apply_resource_rights_from_iso_use_constraints_ignores_access_constraints():
    rights_uri = (
        "http://inspire.ec.europa.eu/metadata-codelist/"
        "ConditionsApplyingToAccessAndUse/noConditionsApply"
    )
    xml_tree = _xml_with_constraints(f"""
      <gmd:resourceConstraints>
        <gmd:MD_LegalConstraints>
          <gmd:accessConstraints>
            <gmd:MD_RestrictionCode codeListValue="otherRestrictions"/>
          </gmd:accessConstraints>
          <gmd:otherConstraints>
            <gmx:Anchor xlink:href="{rights_uri}">
              No conditions apply to access and use
            </gmx:Anchor>
          </gmd:otherConstraints>
        </gmd:MD_LegalConstraints>
      </gmd:resourceConstraints>
    """)
    package_dict = {"resources": [{"name": "one"}]}
    harvest_object = _harvest_object_with_config({
        "resource_rights_from_use_constraints": True,
    })

    apply_resource_rights_from_iso_use_constraints(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert "rights" not in package_dict["resources"][0]


def test_apply_resource_rights_from_iso_use_constraints_ignores_other_codelists():
    xml_tree = _xml_with_constraints("""
      <gmd:resourceConstraints>
        <gmd:MD_LegalConstraints>
          <gmd:useConstraints>
            <gmd:MD_RestrictionCode codeListValue="otherRestrictions"/>
          </gmd:useConstraints>
          <gmd:otherConstraints>
            <gmx:Anchor
              xlink:href="http://example.com/other-restriction">
              Other restriction
            </gmx:Anchor>
          </gmd:otherConstraints>
        </gmd:MD_LegalConstraints>
      </gmd:resourceConstraints>
    """)
    package_dict = {"resources": [{"name": "one"}]}
    harvest_object = _harvest_object_with_config({
        "resource_rights_from_use_constraints": True,
    })

    apply_resource_rights_from_iso_use_constraints(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert "rights" not in package_dict["resources"][0]


def test_apply_resource_rights_from_iso_use_constraints_uses_plain_text_by_default():
    rights_text = (
        "Δεν έχουν προσδιοριστεί οι όροι πρόσβασης και χρήσης. "
        "Η χρήση διέπεται από CC BY-SA 4.0 "
        "(https://creativecommons.org/licenses/by-sa/4.0/deed.el)."
    )
    xml_tree = _xml_with_constraints(f"""
      <gmd:resourceConstraints>
        <gmd:MD_LegalConstraints>
          <gmd:useConstraints>
            <gmd:MD_RestrictionCode codeListValue="otherRestrictions"/>
          </gmd:useConstraints>
          <gmd:otherConstraints>
            <gco:CharacterString>{rights_text}</gco:CharacterString>
          </gmd:otherConstraints>
        </gmd:MD_LegalConstraints>
      </gmd:resourceConstraints>
    """)
    package_dict = {"resources": [{"name": "one"}]}
    harvest_object = _harvest_object_with_config({})

    apply_resource_rights_from_iso_use_constraints(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"][0]["rights"] == rights_text
    assert package_dict["resources"][0]["license_url"] == (
        "https://creativecommons.org/licenses/by-sa/4.0/deed.el"
    )
    assert package_dict["resources"][0]["license_title"] == (
        "https://creativecommons.org/licenses/by-sa/4.0/deed.el"
    )


def test_apply_resource_rights_from_iso_use_constraints_plain_text_can_be_disabled():
    xml_tree = _xml_with_constraints("""
      <gmd:resourceConstraints>
        <gmd:MD_LegalConstraints>
          <gmd:useConstraints>
            <gmd:MD_RestrictionCode codeListValue="otherRestrictions"/>
          </gmd:useConstraints>
          <gmd:otherConstraints>
            <gco:CharacterString>Plain use conditions.</gco:CharacterString>
          </gmd:otherConstraints>
        </gmd:MD_LegalConstraints>
      </gmd:resourceConstraints>
    """)
    package_dict = {"resources": [{"name": "one"}]}
    harvest_object = _harvest_object_with_config({
        "resource_rights_plain_text_from_use_constraints": False,
    })

    apply_resource_rights_from_iso_use_constraints(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert "rights" not in package_dict["resources"][0]


def test_apply_resource_rights_from_iso_use_constraints_prefers_inspire_uri():
    rights_uri = (
        "http://inspire.ec.europa.eu/metadata-codelist/"
        "ConditionsApplyingToAccessAndUse/noConditionsApply"
    )
    xml_tree = _xml_with_constraints(f"""
      <gmd:resourceConstraints>
        <gmd:MD_LegalConstraints>
          <gmd:useConstraints>
            <gmd:MD_RestrictionCode codeListValue="otherRestrictions"/>
          </gmd:useConstraints>
          <gmd:otherConstraints>
            <gmx:Anchor xlink:href="{rights_uri}">
              No conditions apply to access and use
            </gmx:Anchor>
          </gmd:otherConstraints>
          <gmd:otherConstraints>
            <gco:CharacterString>Plain use conditions.</gco:CharacterString>
          </gmd:otherConstraints>
        </gmd:MD_LegalConstraints>
      </gmd:resourceConstraints>
    """)
    package_dict = {"resources": [{"name": "one"}]}
    harvest_object = _harvest_object_with_config({})

    apply_resource_rights_from_iso_use_constraints(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"][0]["rights"] == (
        f"{rights_uri}\n\nNo conditions apply to access and use"
    )


def test_apply_resource_access_url_from_url_requires_config():
    package_dict = {"resources": [{"url": "https://example.gov.gr/data.csv"}]}
    harvest_object = _harvest_object_with_config({})

    apply_resource_access_url_from_url(package_dict, harvest_object)

    assert "access_url" not in package_dict["resources"][0]


def test_apply_resource_access_url_from_url_sets_url_as_access_url():
    package_dict = {
        "resources": [
            {"url": "https://example.gov.gr/data.csv"},
            {"url": " https://example.gov.gr/wms "},
        ]
    }
    harvest_object = _harvest_object_with_config({
        "resource_access_url_from_url": True,
    })

    apply_resource_access_url_from_url(package_dict, harvest_object)

    assert package_dict["resources"][0]["access_url"] == (
        "https://example.gov.gr/data.csv"
    )
    assert package_dict["resources"][1]["access_url"] == (
        "https://example.gov.gr/wms"
    )


def test_apply_resource_access_url_from_url_ignores_resource_without_url():
    package_dict = {"resources": [{"name": "No URL"}]}
    harvest_object = _harvest_object_with_config({
        "resource_access_url_from_url": True,
    })

    apply_resource_access_url_from_url(package_dict, harvest_object)

    assert "access_url" not in package_dict["resources"][0]


def test_apply_resource_access_url_from_url_preserves_existing_access_url():
    package_dict = {
        "resources": [{
            "url": "https://example.gov.gr/data.csv",
            "access_url": "https://existing.example/access",
        }]
    }
    harvest_object = _harvest_object_with_config({
        "resource_access_url_from_url": True,
    })

    apply_resource_access_url_from_url(package_dict, harvest_object)

    assert (
        package_dict["resources"][0]["access_url"]
        == "https://existing.example/access"
    )


def test_apply_resource_description_from_name_requires_config():
    package_dict = {"resources": [{"name": "Dataset resource"}]}
    harvest_object = _harvest_object_with_config({})

    apply_resource_description_from_name(package_dict, harvest_object)

    assert "description_translated" not in package_dict["resources"][0]


def test_apply_resource_description_from_name_uses_translated_name():
    package_dict = {
        "resources": [{
            "name_translated": {
                "el": "Ελληνικό όνομα",
                "en": "English name",
            },
        }]
    }
    harvest_object = _harvest_object_with_config({
        "resource_description_from_name": True,
    })

    apply_resource_description_from_name(package_dict, harvest_object)

    assert package_dict["resources"][0]["description_translated"] == {
        "el": "Ελληνικό όνομα",
        "en": "English name",
    }


def test_apply_resource_description_from_name_uses_plain_name_for_both_languages():
    package_dict = {"resources": [{"name": "Dataset resource"}]}
    harvest_object = _harvest_object_with_config({
        "resource_description_from_name": True,
    })

    apply_resource_description_from_name(package_dict, harvest_object)

    assert package_dict["resources"][0]["description_translated"] == {
        "el": "Dataset resource",
        "en": "Dataset resource",
    }


def test_apply_resource_description_from_name_preserves_existing_description():
    package_dict = {
        "resources": [{
            "name": "Dataset resource",
            "description_translated": {
                "el": "Υπάρχουσα περιγραφή",
                "en": "Existing description",
            },
        }]
    }
    harvest_object = _harvest_object_with_config({
        "resource_description_from_name": True,
    })

    apply_resource_description_from_name(package_dict, harvest_object)

    assert package_dict["resources"][0]["description_translated"] == {
        "el": "Υπάρχουσα περιγραφή",
        "en": "Existing description",
    }


def test_apply_resource_description_from_name_replaces_empty_translated_description():
    package_dict = {
        "resources": [{
            "name": "Dataset resource",
            "name_translated": {
                "el": "",
                "en": "",
            },
            "description_translated": {
                "el": "",
                "en": "",
            },
        }]
    }
    harvest_object = _harvest_object_with_config({
        "resource_description_from_name": True,
    })

    apply_resource_description_from_name(package_dict, harvest_object)

    assert package_dict["resources"][0]["description_translated"] == {
        "el": "Dataset resource",
        "en": "Dataset resource",
    }


def test_extract_distribution_format_iana_mimetype():
    mimetype = "https://www.iana.org/assignments/media-types/image/tiff"
    xml_tree = _xml_with_distribution_format(mimetype)

    assert extract_distribution_format_iana_mimetype(xml_tree) == mimetype


def test_extract_distribution_format_iana_mimetype_ignores_non_iana_value():
    xml_tree = _xml_with_distribution_format("image/tiff")

    assert extract_distribution_format_iana_mimetype(xml_tree) == ""


def test_apply_resource_mimetype_from_distribution_format_requires_config(monkeypatch):
    mimetype = "https://www.iana.org/assignments/media-types/image/tiff"
    xml_tree = _xml_with_distribution_format(mimetype)
    package_dict = {"resources": [{"name": "one"}, {"name": "two"}]}
    harvest_object = _harvest_object_with_config({})

    monkeypatch.setattr(
        "ckanext.data_gov_gr.logic.harvest_mapping."
        "_is_iana_mimetype_in_media_types_vocabulary",
        lambda value: True,
    )

    apply_resource_mimetype_from_distribution_format(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert "mimetype" not in package_dict["resources"][0]
    assert "mimetype" not in package_dict["resources"][1]


def test_apply_resource_mimetype_from_distribution_format_sets_all_resources(
    monkeypatch,
):
    mimetype = "https://www.iana.org/assignments/media-types/image/tiff"
    xml_tree = _xml_with_distribution_format(mimetype)
    package_dict = {
        "resources": [
            {"name": "one"},
            {"name": "two", "mimetype": ""},
        ]
    }
    harvest_object = _harvest_object_with_config({
        "resource_mimetype_from_distribution_format": True,
    })

    monkeypatch.setattr(
        "ckanext.data_gov_gr.logic.harvest_mapping."
        "_is_iana_mimetype_in_media_types_vocabulary",
        lambda value: value == mimetype,
    )

    apply_resource_mimetype_from_distribution_format(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"][0]["mimetype"] == mimetype
    assert package_dict["resources"][1]["mimetype"] == mimetype


def test_apply_resource_mimetype_from_distribution_format_preserves_existing(
    monkeypatch,
):
    mimetype = "https://www.iana.org/assignments/media-types/image/tiff"
    existing = "https://www.iana.org/assignments/media-types/text/csv"
    xml_tree = _xml_with_distribution_format(mimetype)
    package_dict = {
        "resources": [
            {"name": "one", "mimetype": existing},
            {"name": "two"},
        ]
    }
    harvest_object = _harvest_object_with_config({
        "resource_mimetype_from_distribution_format": True,
    })

    monkeypatch.setattr(
        "ckanext.data_gov_gr.logic.harvest_mapping."
        "_is_iana_mimetype_in_media_types_vocabulary",
        lambda value: value == mimetype,
    )

    apply_resource_mimetype_from_distribution_format(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert package_dict["resources"][0]["mimetype"] == existing
    assert package_dict["resources"][1]["mimetype"] == mimetype


def test_apply_resource_mimetype_from_distribution_format_requires_vocabulary_match(
    monkeypatch,
):
    mimetype = "https://www.iana.org/assignments/media-types/image/tiff"
    xml_tree = _xml_with_distribution_format(mimetype)
    package_dict = {"resources": [{"name": "one"}]}
    harvest_object = _harvest_object_with_config({
        "resource_mimetype_from_distribution_format": True,
    })

    monkeypatch.setattr(
        "ckanext.data_gov_gr.logic.harvest_mapping."
        "_is_iana_mimetype_in_media_types_vocabulary",
        lambda value: False,
    )

    apply_resource_mimetype_from_distribution_format(
        package_dict,
        xml_tree,
        harvest_object,
    )

    assert "mimetype" not in package_dict["resources"][0]


def test_iana_mimetype_vocabulary_check_uses_value_uri_only(monkeypatch):
    mimetype = "https://www.iana.org/assignments/media-types/image/tiff"

    def fake_get_action(action_name):
        assert action_name == "vocabularyadmin_vocabulary_show"

        def fake_vocabulary_show(context, data_dict):
            assert data_dict == {"id": "Media types"}
            return {"tags": [{"name": mimetype}]}

        return fake_vocabulary_show

    import ckan.plugins.toolkit as toolkit

    monkeypatch.setattr(toolkit, "get_action", fake_get_action)

    assert (
        harvest_mapping._is_iana_mimetype_in_media_types_vocabulary(mimetype)
        is False
    )


def test_iana_mimetype_vocabulary_check_accepts_matching_value_uri(monkeypatch):
    mimetype = "https://www.iana.org/assignments/media-types/image/tiff"

    def fake_get_action(action_name):
        assert action_name == "vocabularyadmin_vocabulary_show"

        def fake_vocabulary_show(context, data_dict):
            assert data_dict == {"id": "Media types"}
            return {"tags": [{"value_uri": mimetype}]}

        return fake_vocabulary_show

    import ckan.plugins.toolkit as toolkit

    monkeypatch.setattr(toolkit, "get_action", fake_get_action)

    assert harvest_mapping._is_iana_mimetype_in_media_types_vocabulary(mimetype)


def test_apply_resource_format_legacy_infers_extension_from_free_text_name():
    resource_name = "Υπηρεσίες Απεικόνισης (WMS) Δ. Κερατσινίου-Δραπετσώνας"
    resource_url = "https://gis.piraeus.gov.gr/geoserver/web"
    xml_tree = _xml_with_online_resource(resource_name, resource_url)
    package_dict = {"resources": [{"name": resource_name, "url": resource_url}]}

    apply_resource_format_from_iso19139(
        package_dict,
        xml_tree,
        overwrite=True,
        harvest_object=_harvest_object_with_config({}),
    )

    assert package_dict["resources"][0]["format"] == " ΚΕΡΑΤΣΙΝΊΟΥ-ΔΡΑΠΕΤΣΏΝΑΣ"


def test_apply_resource_format_safe_inference_ignores_free_text_name_extension():
    resource_name = "Υπηρεσίες Απεικόνισης (WMS) Δ. Κερατσινίου-Δραπετσώνας"
    resource_url = "https://gis.piraeus.gov.gr/geoserver/web"
    xml_tree = _xml_with_online_resource(resource_name, resource_url)
    package_dict = {"resources": [{"name": resource_name, "url": resource_url}]}

    apply_resource_format_from_iso19139(
        package_dict,
        xml_tree,
        overwrite=True,
        harvest_object=_harvest_object_with_config({
            "safe_resource_format_inference": True,
        }),
    )

    assert "format" not in package_dict["resources"][0]


def test_apply_resource_format_safe_inference_keeps_filename_name_extension():
    resource_name = "dataset.geojson"
    resource_url = "https://example.gov.gr/download"
    xml_tree = _xml_with_online_resource(resource_name, resource_url)
    package_dict = {"resources": [{"name": resource_name, "url": resource_url}]}

    apply_resource_format_from_iso19139(
        package_dict,
        xml_tree,
        overwrite=True,
        harvest_object=_harvest_object_with_config({
            "safe_resource_format_inference": True,
        }),
    )

    assert package_dict["resources"][0]["format"] == "GeoJSON"


def test_apply_resource_format_safe_inference_ignores_inspire_layer_name_extension():
    resource_name = "NZ.Flood"
    resource_url = (
        "http://geoportal.ypen.gr/geoserver/fd-hhp-wms/ows?"
        "service=wms&amp;version=1.3.0&amp;request=GetCapabilities"
    )
    xml_tree = _xml_with_online_resource(
        resource_name,
        resource_url,
        protocol="OGC:WMS-1.3.0-http-get-map",
    )
    package_dict = {"resources": [{"name": resource_name, "url": resource_url}]}

    apply_resource_format_from_iso19139(
        package_dict,
        xml_tree,
        overwrite=True,
        harvest_object=_harvest_object_with_config({
            "safe_resource_format_inference": True,
        }),
    )

    assert package_dict["resources"][0]["format"] == "WMS"


def test_apply_resource_format_safe_inference_keeps_geojson_from_wfs_url():
    resource_name = "water_fd_rzlp:RiskZone"
    resource_url = (
        "https://example.gov.gr/geoserver/wfs?"
        "service=WFS&amp;request=GetFeature&amp;outputFormat=application/json"
    )
    xml_tree = _xml_with_online_resource(
        resource_name,
        resource_url,
        protocol="OGC:WFS",
    )
    package_dict = {"resources": [{"name": resource_name, "url": resource_url}]}

    apply_resource_format_from_iso19139(
        package_dict,
        xml_tree,
        overwrite=True,
        harvest_object=_harvest_object_with_config({
            "safe_resource_format_inference": True,
        }),
    )

    assert package_dict["resources"][0]["format"] == "GeoJSON"


def test_apply_resource_format_matches_same_name_url_by_protocol():
    xml_tree = _xml_with_online_resources(
        {
            "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
            "protocol": "OGC:WMS",
            "name": "geonode:paidikoi_stathmoi",
        },
        {
            "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
            "protocol": "OGC:WFS",
            "name": "geonode:paidikoi_stathmoi",
        },
    )
    package_dict = {
        "resources": [
            {
                "name": "geonode:paidikoi_stathmoi",
                "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
                "resource_locator_protocol": "OGC:WMS",
            },
            {
                "name": "geonode:paidikoi_stathmoi",
                "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
                "resource_locator_protocol": "OGC:WFS",
            },
        ]
    }

    apply_resource_format_from_iso19139(
        package_dict,
        xml_tree,
        overwrite=True,
        harvest_object=_harvest_object_with_config({
            "safe_resource_format_inference": True,
        }),
    )

    assert package_dict["resources"][0]["format"] == "WMS"
    assert package_dict["resources"][1]["format"] == "WFS"


def test_apply_resource_format_skips_ambiguous_same_name_url_without_protocol():
    xml_tree = _xml_with_online_resources(
        {
            "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
            "protocol": "OGC:WMS",
            "name": "geonode:paidikoi_stathmoi",
        },
        {
            "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
            "protocol": "OGC:WFS",
            "name": "geonode:paidikoi_stathmoi",
        },
    )
    package_dict = {
        "resources": [{
            "name": "geonode:paidikoi_stathmoi",
            "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
        }]
    }

    apply_resource_format_from_iso19139(
        package_dict,
        xml_tree,
        overwrite=True,
        harvest_object=_harvest_object_with_config({
            "safe_resource_format_inference": True,
        }),
    )

    assert "format" not in package_dict["resources"][0]


def test_apply_resource_format_falls_back_to_unique_name_url_without_protocol():
    xml_tree = _xml_with_online_resources({
        "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
        "protocol": "OGC:WMS",
        "name": "geonode:paidikoi_stathmoi",
    })
    package_dict = {
        "resources": [{
            "name": "geonode:paidikoi_stathmoi",
            "url": "https://gis.nikaia-rentis.gov.gr/geoserver/ows",
        }]
    }

    apply_resource_format_from_iso19139(
        package_dict,
        xml_tree,
        overwrite=True,
        harvest_object=_harvest_object_with_config({
            "safe_resource_format_inference": True,
        }),
    )

    assert package_dict["resources"][0]["format"] == "WMS"
