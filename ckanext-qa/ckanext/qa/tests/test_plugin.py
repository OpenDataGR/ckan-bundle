# -*- coding: utf-8 -*-
'''Tests για τις δηλωμένες ρυθμίσεις του QA (OD-895).'''
import logging

import pytest

from ckan import plugins
from ckan.plugins.toolkit import config

from ckanext.archiver import job_dedup
from ckanext.qa import lib as qa_lib


@pytest.mark.skipif(not hasattr(plugins, 'IConfigDeclaration'), reason='CKAN lacks config declarations')
@pytest.mark.usefixtures('with_plugins')
@pytest.mark.ckan_config('ckan.plugins', 'qa archiver report')
@pytest.mark.ckan_config('ckanext.qa.openness_mode', 'metadata_only')
@pytest.mark.ckan_config('ckanext.qa.dedup_strategy', 'none')
@pytest.mark.ckan_config('ckanext.qa.qsv_bin', 'qsv-test')
@pytest.mark.ckan_config('ckanext.qa.queue.priority', 'qa_priority')
@pytest.mark.ckan_config('ckanext.qa.queue.bulk', 'qa_bulk')
@pytest.mark.ckan_config('qa.resource_format_openness_scores_json', '/tmp/qa-scores-test.json')
def test_qa_config_declarations(caplog):
    settings = {
        'ckanext.qa.openness_mode': 'metadata_only',
        'ckanext.qa.dedup_strategy': 'none',
        'ckanext.qa.qsv_bin': 'qsv-test',
        'ckanext.qa.queue.priority': 'qa_priority',
        'ckanext.qa.queue.bulk': 'qa_bulk',
        'qa.resource_format_openness_scores_json': '/tmp/qa-scores-test.json',
    }
    with caplog.at_level(logging.WARNING, logger='ckan.common'):
        assert qa_lib.openness_mode() == 'metadata_only'
        assert job_dedup.get_strategy('qa') == 'none'
        assert qa_lib.resolve_queue('priority') == 'qa_priority'
        assert qa_lib.resolve_queue('bulk') == 'qa_bulk'
        assert config.get('ckanext.qa.qsv_bin') == 'qsv-test'
        assert config.get('qa.resource_format_openness_scores_json') == '/tmp/qa-scores-test.json'
    for option in settings:
        assert config.is_declared(option)
        assert 'Option %s is not declared' % option not in caplog.messages
