"""CKAN resources on Azure, with local signing and in-memory blob I/O."""
import base64
from datetime import datetime, timedelta, timezone
from secrets import token_bytes
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest
from azure.storage import blob
from libcloud.storage.base import Container, Object
from libcloud.storage.drivers.azure_blobs import AzureBlobsStorageDriver

from ckan.tests import factories, helpers
from ckanext.cloudstorage import storage


@pytest.fixture(autouse=True)
def azure_config(ckan_config, monkeypatch):
    options = {
        "key": "ckantest",
        "secret": base64.b64encode(token_bytes(32)).decode("ascii"),
    }
    settings = {
        "driver": "AZURE_BLOBS",
        "driver_options": repr(options),
        "container_name": "test-resources",
        "use_secure_urls": True,
        "guess_mimetype": False,
    }
    for key, value in settings.items():
        monkeypatch.setitem(ckan_config, "ckanext.cloudstorage." + key, value)


@pytest.fixture
def blobs(monkeypatch):
    """Keep Azure SDK uploads and Libcloud deletions in the same store."""
    files = {}

    def upload(client, data, *, overwrite):
        assert client.account_name == "ckantest"
        assert client.container_name == "test-resources"
        assert overwrite is True
        files[client.blob_name] = data.read()

    def container(driver, container_name):
        assert container_name == "test-resources"
        return Container(container_name, {}, driver)

    def get(driver, container_name, object_name):
        bucket = container(driver, container_name)
        return Object(
            object_name, len(files[object_name]), None, {}, {}, bucket, driver
        )

    def objects(driver, container, prefix):
        for name in list(files):
            if name.startswith(prefix):
                yield get(driver, container.name, name)

    def delete(driver, obj):
        del files[obj.name]
        return True

    monkeypatch.setattr(blob.BlobClient, "upload_blob", upload)
    driver = AzureBlobsStorageDriver
    monkeypatch.setattr(driver, "get_container", container)
    monkeypatch.setattr(driver, "get_object", get)
    monkeypatch.setattr(driver, "iterate_container_objects", objects)
    monkeypatch.setattr(driver, "delete_object", delete)
    return files


def test_default_sas_lifetime(ckan_config, monkeypatch):
    monkeypatch.delitem(
        ckan_config, "ckanext.cloudstorage.secure_ttl", raising=False
    )
    now = datetime(2030, 1, 1)
    uploader = storage.ResourceCloudStorage({})
    with patch.object(storage, "datetime") as clock:
        clock.utcnow.return_value = now
        url = uploader.get_url_from_filename("test-id", "sample.csv")

    expiry = parse_qs(urlsplit(url).query)["se"][0]
    assert datetime.fromisoformat(expiry.replace("Z", "+00:00")) == (
        now.replace(tzinfo=timezone.utc) + timedelta(hours=1)
    )


@pytest.mark.usefixtures("with_plugins", "clean_index")
class TestAzureResources:
    def test_greek_filename_and_binary_contents(
        self, app, create_with_upload, blobs
    ):
        data = b"\x00\xff\x01\r\n\x80"
        resource = create_with_upload(
            data, "Στοιχεία Αθήνας.bin", package_id=factories.Dataset()["id"]
        )
        path = f"resources/{resource['id']}/stoixeia-athinas.bin"
        assert resource["url_type"] == "upload"
        assert blobs == {path: data}

        response = app.get(
            urlsplit(resource["url"]).path, status=302, follow_redirects=False
        )
        location = urlsplit(response.headers["Location"])
        assert location.scheme == "https"
        assert location.hostname == "ckantest.blob.core.windows.net"
        assert location.path == "/test-resources/" + path
        params = parse_qs(location.query)
        assert params["sp"] == ["r"]
        assert params["sr"] == ["b"]
        assert "sig" in params

    def test_private_resource_denied_before_signing(
        self, app, create_with_upload, blobs
    ):
        dataset = factories.Dataset(
            private=True, owner_org=factories.Organization()["id"]
        )
        resource = create_with_upload(
            b"private", "data.csv", package_id=dataset["id"]
        )
        user = factories.UserWithToken()
        with patch.object(blob, "generate_blob_sas") as sign:
            app.get(
                urlsplit(resource["url"]).path,
                headers={"Authorization": user["token"]},
                status=401,
                follow_redirects=False,
            )
        sign.assert_not_called()

    def test_replace_same_filename(self, create_with_upload, blobs):
        resource = create_with_upload(
            b"first", "data.csv", package_id=factories.Dataset()["id"]
        )
        path = f"resources/{resource['id']}/data.csv"
        assert blobs == {path: b"first"}
        create_with_upload(
            b"later", "data.csv", action="resource_update", id=resource["id"]
        )
        assert blobs == {path: b"later"}

    @pytest.mark.parametrize("leave_files", [False, True])
    def test_delete_after_rename(
        self, create_with_upload, blobs, ckan_config, monkeypatch, leave_files
    ):
        monkeypatch.setitem(
            ckan_config, "ckanext.cloudstorage.leave_files", leave_files
        )
        other = {"resources/other/data.csv": b"unrelated"}
        blobs.update(other)
        resource = create_with_upload(
            b"old", "data.csv", package_id=factories.Dataset()["id"]
        )
        rid = resource["id"]
        create_with_upload(
            b"new", "updated.csv", action="resource_update", id=rid
        )
        before = {
            **other,
            f"resources/{rid}/data.csv": b"old",
            f"resources/{rid}/updated.csv": b"new",
        }
        assert blobs == before
        helpers.call_action("resource_delete", id=rid)
        assert blobs == (before if leave_files else other)
