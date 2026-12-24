import logging

import pytest
import six
from bs4 import BeautifulSoup
from ckan import model
from ckan import plugins as p
from ckan.plugins import toolkit as tk
from ckan.tests import factories
import ckanext.report.model as report_model
from ckanext.report import lib as report_lib


def _assert_in_body(string, response):
    if six.PY2:
        assert string in response.body.decode('utf8')
    else:
        assert string in response.body


def _assert_status(res, code_int):
    if hasattr(res, 'status_code'):
        assert res.status_code == code_int
    elif hasattr(res, 'status_int'):
        assert res.status_int == code_int
    else:
        raise NotImplementedError('No status for response')


@pytest.fixture
def report_setup():
    report_model.init_tables()
    # The report cache can outlive CKAN's clean_db fixture.
    model.Session.query(report_model.DataCache).filter(
        report_model.DataCache.key.like('tagless-datasets?%')
    ).delete(synchronize_session=False)
    model.Session.commit()


@pytest.mark.ckan_config(u'ckan.plugins', u'report tagless_report')
@pytest.mark.usefixtures(u'clean_db', u'with_plugins', u'report_setup')
class TestReportPlugin(object):

    def test_report_routes(self, app):
        u"""Test report routes"""
        res = app.get(u'/report')

        _assert_in_body(u"Reports", res)

    def test_tagless_report_listed(self, app):
        html = BeautifulSoup(app.get('/report').body, 'html.parser')
        link = html.select_one('a[href="/report/tagless-datasets"]')
        assert link is not None
        assert link.get_text(strip=True) == 'Κάλυψη ετικετών συνόλων δεδομένων'

    def test_tagless_report(self, app):
        org = factories.Organization(title='Transport Agency')
        untagged = factories.Dataset(owner_org=org['id'], tags=[])
        tagged = factories.Dataset(owner_org=org['id'], tags=[{'name': 'roads'}])
        other = factories.Organization(title='Other Agency')
        factories.Dataset(owner_org=other['id'], tags=[])

        res = app.get('/report/tagless-datasets')
        _assert_in_body(
            'Σύνοψη ανά οργανισμό και ανά σύνολο δεδομένων για την ύπαρξη ετικετών.',
            res,
        )
        summary = BeautifulSoup(res.body, 'html.parser')
        rows = summary.select('#report-table tbody tr')
        assert len(rows) == 2
        by_org = {row.a.get_text(strip=True): row for row in rows}
        # Total datasets, datasets without tags, datasets with tags.
        counts = {
            title: [td.get_text(strip=True) for td in row.find_all('td')[1:4]]
            for title, row in by_org.items()
        }
        assert counts == {
            org['title']: ['2', '1', '1'],
            other['title']: ['1', '1', '0'],
        }

        detail = app.get(by_org[org['title']].a['href'], follow_redirects=True)
        rows = BeautifulSoup(detail.body, 'html.parser').select('#report-table tbody tr')
        assert len(rows) == 2
        assert {
            row.a['href']: row.find_all('td')[1].get_text(strip=True)
            for row in rows
        } == {
            '/dataset/' + untagged['name']: 'Όχι',
            '/dataset/' + tagged['name']: 'Ναι',
        }

    def test_tagless_report_csv(self, app):
        u"""Test tagless report generation"""
        dataset1 = factories.Dataset()  # noqa F841
        dataset2 = factories.Dataset()  # noqa F841

        res = app.get(u'/report/tagless-datasets?format=csv')
        _assert_status(res, 200)

    def test_tagless_report_json(self, app):
        u"""Test tagless report generation"""
        dataset1 = factories.Dataset()  # noqa F841
        dataset2 = factories.Dataset()  # noqa F841
        res = app.get(u'/report/tagless-datasets?format=json')
        _assert_status(res, 200)

    def test_tagless_report_refresh_ok(self, app):
        u"""Test tagless refresh report"""
        user = factories.Sysadmin()
        dataset = factories.Dataset()  # noqa F841
        env = {'REMOTE_USER': user['name'].encode('ascii')}

        res = app.post('/report/tagless-datasets', extra_environ=env)

        # for CKAN >= 2.9, the response is not a redirect
        if tk.check_ckan_version(min_version="2.9.0"):
            _assert_status(res, 200)
        else:
            _assert_status(res, 302)
            assert res.headers.get('Location') == 'http://localhost:5000/report/tagless-datasets'


@pytest.mark.skipif(not hasattr(p, 'IConfigDeclaration'), reason='CKAN lacks config declarations')
@pytest.mark.usefixtures('with_plugins')
@pytest.mark.ckan_config('ckan.plugins', 'report')
@pytest.mark.ckan_config('ckanext-report.notes.dataset', "'test-note'")
def test_report_config_declarations(caplog):
    option = 'ckanext-report.notes.dataset'
    with caplog.at_level(logging.WARNING, logger='ckan.common'):
        assert report_lib.dataset_notes(None) == 'test-note'
    assert tk.config.is_declared(option)
    assert 'Option %s is not declared' % option not in caplog.messages
