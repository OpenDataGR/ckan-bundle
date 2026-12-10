"""Tests for plugin.py."""
import logging

import pytest

from ckan import plugins
from ckan.plugins.toolkit import config

import ckanext.azurefilestore.plugin as plugin

def test_plugin():
    pass


@pytest.mark.skipif(not hasattr(plugins, 'IConfigDeclaration'), reason='CKAN lacks config declarations')
@pytest.mark.usefixtures('with_plugins')
@pytest.mark.ckan_config('ckan.plugins', 'azurefilestore')
# Χωρίς σύνδεση στο Azure κατά τη φόρτωση του plugin.
@pytest.mark.ckan_config('ckanext.azurefilestore.check_access_on_startup', 'false')
@pytest.mark.ckan_config('ckanext.azurefilestore.connect_str', 'test-connection-string')
@pytest.mark.ckan_config('ckanext.azurefilestore.container_name', 'test-container')
@pytest.mark.ckan_config('ckanext.azurefilestore.storage_account', 'testaccount')
@pytest.mark.ckan_config('ckanext.azurefilestore.account_key', 'test-key')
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
