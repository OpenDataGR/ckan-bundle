# -*- coding: utf-8 -*-
'''Tests για τις δηλωμένες ρυθμίσεις του archiver (OD-895).'''
import importlib
import logging

import pytest

from ckan import plugins
from ckan.plugins.toolkit import config

from ckanext.archiver import default_settings
from ckanext.archiver import job_dedup
from ckanext.archiver import lib


@pytest.mark.skipif(not hasattr(plugins, 'IConfigDeclaration'), reason='CKAN lacks config declarations')
@pytest.mark.usefixtures('with_plugins')
@pytest.mark.ckan_config('ckan.plugins', 'archiver')
@pytest.mark.ckan_config('ckanext.archiver.dedup_strategy', 'none')
@pytest.mark.ckan_config('ckanext.archiver.queue.priority', 'archiver_priority')
@pytest.mark.ckan_config('ckanext.archiver.queue.bulk', 'archiver_bulk')
@pytest.mark.ckan_config('ckanext.archiver.check_only.timeout', '20')
@pytest.mark.ckan_config('ckanext.archiver.check_only.host_timeout_limit', '5')
@pytest.mark.ckan_config('ckanext.archiver.check_only.retries', '2')
@pytest.mark.ckan_config('ckanext.archiver.check_only.failure_threshold', '4')
@pytest.mark.ckan_config('ckanext.archiver.job_timeout', '120')
@pytest.mark.ckan_config('ckanext-archiver.cache_url_root', 'http://cache.example.test/')
@pytest.mark.ckan_config('ckanext-archiver.archive_dir', '/tmp/archiver-test')
@pytest.mark.ckan_config('ckan.site_url_internally', 'http://ckan.internal.test')
def test_archiver_config_declarations(caplog):
    options = (
        'ckanext.archiver.dedup_strategy',
        'ckanext.archiver.queue.priority',
        'ckanext.archiver.queue.bulk',
        'ckanext.archiver.check_only.timeout',
        'ckanext.archiver.check_only.host_timeout_limit',
        'ckanext.archiver.check_only.retries',
        'ckanext.archiver.check_only.failure_threshold',
        'ckanext.archiver.job_timeout',
        'ckanext-archiver.cache_url_root',
        'ckanext-archiver.archive_dir',
        'ckan.site_url_internally',
    )
    with caplog.at_level(logging.WARNING, logger='ckan.common'):
        assert job_dedup.get_strategy('archiver') == 'none'
        assert lib.resolve_queue('priority') == 'archiver_priority'
        assert lib.resolve_queue('bulk') == 'archiver_bulk'
        assert lib.check_only_timeout() == 20
        assert lib.check_only_host_timeout_limit() == 5
        assert lib.check_only_retries() == 2
        assert lib.check_only_failure_threshold() == 4
        assert lib._job_rq_kwargs() == {'timeout': 120}
        assert config.get('ckanext-archiver.cache_url_root') == 'http://cache.example.test/'
        assert config.get('ckanext-archiver.archive_dir') == '/tmp/archiver-test'
        assert config.get('ckan.site_url_internally') == 'http://ckan.internal.test'
    for option in options:
        assert config.is_declared(option)
        assert 'Option %s is not declared' % option not in caplog.messages


def test_archive_dir_falls_back_when_missing(monkeypatch):
    '''Χωρίς ckanext-archiver.archive_dir στο ini, το κλειδί (δηλωμένο χωρίς
    default) υπάρχει στο config ως None· το ARCHIVE_DIR πρέπει να μείνει
    /tmp/archive και όταν το default_settings φορτωθεί μετά την εκκίνηση.'''
    monkeypatch.setitem(config, 'ckanext-archiver.archive_dir', None)
    try:
        importlib.reload(default_settings)
        assert default_settings.ARCHIVE_DIR == '/tmp/archive'
    finally:
        monkeypatch.undo()
        importlib.reload(default_settings)
