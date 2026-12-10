# -*- coding: utf-8 -*-

import logging

import ckan.plugins as p
import pytest
from ckan.tests import factories, helpers
from libcloud.storage.types import ObjectDoesNotExistError

from ckanext.cloudstorage import helpers as cloudstorage_helpers


@pytest.mark.usefixtures("with_driver_options", "with_plugins", "clean_db")
class TestCloudstoragePlugin(object):
    @pytest.mark.parametrize(
        "option",
        (
            "ckanext.cloudstorage.driver",
            "ckanext.cloudstorage.driver_options",
            "ckanext.cloudstorage.container_name",
        ),
    )
    def test_required_config(self, ckan_config, monkeypatch, option):
        """All those config options are essential and cloudstorage will
        prevent application from start if any of them is missing.

        """
        monkeypatch.delitem(ckan_config, option)
        plugin = p.get_plugin("cloudstorage")
        with pytest.raises(RuntimeError, match="configuration option"):
            plugin.configure(ckan_config)

    def test_before_delete(self, create_with_upload):
        """When resource deleted, we must remove corresponding file from S3."""
        name = "test.txt"
        resource = create_with_upload(
            "hello world",
            name,
            name=name,
            package_id=factories.Dataset()["id"],
        )
        plugin = p.get_plugin("cloudstorage")
        uploader = plugin.get_resource_uploader(resource)
        assert uploader.get_url_from_filename(resource["id"], name)

        helpers.call_action("resource_delete", id=resource["id"])
        assert uploader.get_url_from_filename(resource["id"], name) is None

    def test_before_delete_for_linked_resource(self):
        """Non-uploads don't raise exceptions."""
        resource = factories.Resource()
        helpers.call_action("resource_delete", id=resource["id"])
        with pytest.raises(p.toolkit.ObjectNotFound):
            helpers.call_action("resource_show", id=resource["id"])


@pytest.mark.skipif(not hasattr(p, "IConfigDeclaration"), reason="CKAN lacks config declarations")
@pytest.mark.usefixtures("with_plugins")
@pytest.mark.ckan_config("ckan.plugins", "cloudstorage")
@pytest.mark.ckan_config("ckanext.cloudstorage.driver", "S3")
@pytest.mark.ckan_config("ckanext.cloudstorage.driver_options", "{}")
@pytest.mark.ckan_config("ckanext.cloudstorage.container_name", "test-container")
@pytest.mark.ckan_config("ckanext.cloudstorage.max_upload_size_gb", "2")
def test_config_declarations(caplog):
    settings = {
        "ckanext.cloudstorage.driver": "S3",
        "ckanext.cloudstorage.driver_options": "{}",
        "ckanext.cloudstorage.container_name": "test-container",
        "ckanext.cloudstorage.max_upload_size_gb": "2",
    }
    with caplog.at_level(logging.WARNING, logger="ckan.common"):
        for option, value in settings.items():
            assert p.toolkit.config.get(option) == value
        assert cloudstorage_helpers.max_upload_size() == "2"
    for option in settings:
        assert p.toolkit.config.is_declared(option)
        assert "Option %s is not declared" % option not in caplog.messages
