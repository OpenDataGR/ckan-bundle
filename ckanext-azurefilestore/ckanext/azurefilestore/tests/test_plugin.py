"""Tests for plugin.py."""
import logging
from base64 import b64decode
from io import BytesIO
from unittest.mock import patch

import pytest
from azure.storage.blob import BlobServiceClient
from werkzeug.datastructures import FileStorage

from ckan import plugins
from ckan.plugins.toolkit import config
from ckan.tests import factories

pytestmark = [
    pytest.mark.usefixtures('with_plugins'),
    pytest.mark.ckan_config('ckan.plugins', 'azurefilestore'),
    # Do not contact Azure when CKAN loads the plugin.
    pytest.mark.ckan_config('ckanext.azurefilestore.check_access_on_startup', 'false'),
    pytest.mark.ckan_config('ckanext.azurefilestore.connect_str', 'test-connection-string'),
    pytest.mark.ckan_config('ckanext.azurefilestore.container_name', 'test-container'),
    pytest.mark.ckan_config('ckanext.azurefilestore.storage_account', 'testaccount'),
    pytest.mark.ckan_config('ckanext.azurefilestore.account_key', 'test-key'),
]


@pytest.mark.usefixtures('clean_db')
@pytest.mark.ckan_config('ckanext.azurefilestore.storage_path', 'test-prefix')
@pytest.mark.parametrize('factory, folder', [
    pytest.param(factories.Organization, 'group', id='organization'),
    pytest.param(factories.User, 'user', id='user'),
])
def test_image_upload(factory, folder):
    # A 1x1 PNG.
    content = b64decode(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk'
        '+A8AAQUBAScY42YAAAAASUVORK5CYII='
    )
    image = FileStorage(stream=BytesIO(content), filename='photo.png',
                        content_type='image/png')
    uploaded = []

    def capture_upload(stream, **kwargs):
        uploaded.append(stream.read())

    with patch.object(BlobServiceClient, 'from_connection_string') as connect:
        service = connect.return_value
        blob = service.get_blob_client.return_value
        blob.upload_blob.side_effect = capture_upload
        record = factory.model(image_upload=image)

    assert record.image_url.endswith('photo.png')
    assert '/' not in record.image_url
    service.get_blob_client.assert_called_once_with(
        container='test-container',
        blob=f'test-prefix/storage/uploads/{folder}/{record.image_url}',
    )
    assert uploaded == [content]


@pytest.mark.skipif(not hasattr(plugins, 'IConfigDeclaration'), reason='CKAN lacks config declarations')
def test_azurefilestore_config_declarations(caplog):
    settings = {
        'connect_str': 'test-connection-string',
        'container_name': 'test-container',
        'storage_account': 'testaccount',
        'account_key': 'test-key',
    }
    with caplog.at_level(logging.WARNING, logger='ckan.common'):
        for name, value in settings.items():
            assert config.get('ckanext.azurefilestore.' + name) == value
    for name in settings:
        option = 'ckanext.azurefilestore.' + name
        assert config.is_declared(option)
        assert 'Option %s is not declared' % option not in caplog.messages
