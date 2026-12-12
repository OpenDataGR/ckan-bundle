import csv
from io import StringIO

import pytest
from bs4 import BeautifulSoup
from werkzeug.urls import iri_to_uri
from ckan import model
from ckan.common import config
from ckan.tests import factories
from ckanext.report import external_resource_hosts as report
from ckanext.report import model as report_model


@pytest.mark.parametrize('url,expected', [
    ('HTTPS://user:pass@FILES.Example.org.:8443/a?secret=q#fragment', ('files.example.org', 'https://files.example.org:8443/')),
    ('//192.0.2.1:8080/a', ('192.0.2.1', 'https://192.0.2.1:8080/')),
    ('ftp://[2001:DB8::9]:2121/a', ('2001:db8::9', 'ftp://[2001:db8::9]:2121/')),
    ('https://[::ffff:192.0.2.1]/', ('::ffff:192.0.2.1', 'https://[::ffff:192.0.2.1]/')),
    ('/a/b.csv', None), ('upload.csv', None), ('http://localhost:5000', None),
    ('https://[bad', None), ('http://example.org:bad/a', None), (None, None),
])
def test_url_destinations(url, expected):
    assert report._destination(url) == expected


def test_non_navigable_resource_scheme():
    assert report._resource_link('custom://files.example/data.csv') is None


@pytest.mark.parametrize('extras,expected', [
    ({'name_translated': {'en': 'English'}, 'name_translated-el': ' Ελληνικά '}, 'Ελληνικά'),
    ({'name_translated': '{"el": " ", "en": "English"}'}, 'English'),
    ({'name_translated-en': ' ', 'name_translated-fr': 'Français'}, 'Français'),
    ({'name_translated': 'Παλιό όνομα'}, 'Παλιό όνομα'),
    ({'name_translated': '{invalid'}, ''),
    ({'name_translated': {'el': None, 'en': ' '}}, ''),
])
def test_translated_resource_name(extras, expected):
    assert report._translated_label(extras, 'name_translated') == expected


def csv_rows(response):
    assert response.status_code == 200
    return list(csv.DictReader(StringIO(response.body.lstrip('\ufeff'))))


@pytest.mark.ckan_config('ckan.plugins', 'report tagless_report')
@pytest.mark.ckan_config('ckan.site_url', 'http://portal.example')
@pytest.mark.ckan_config(report.EXCLUSIONS, 'OMIT.Example.  203.0.113.8  [2001:DB8::2]')
@pytest.mark.usefixtures('clean_db', 'with_plugins')
def test_catalogue_report(app):
    report_model.init_tables()
    # cache is owned by the extension and can survive a CKAN database reset
    model.Session.query(report_model.DataCache).filter(
        report_model.DataCache.key.like(report.REPORT_NAME + '?%')).delete(synchronize_session=False)

    admin = factories.SysadminWithToken()
    member = factories.UserWithToken()
    org = factories.Organization(name='org-one', users=[{'name': member['name'], 'capacity': 'admin'}])
    org_two = factories.Organization(name='org-two')
    for pkg, owner, private, kind, state in [
        ('public-one', org['id'], False, 'dataset', 'active'),
        ('public-basic', org['id'], False, 'dataset', 'active'),
        ('private-two', org_two['id'], True, 'dataset', 'active'),
        ('unassigned', None, False, 'dataset', 'active'),
        ('service', org['id'], False, 'data-service', 'active'),
        ('deleted', org['id'], False, 'dataset', 'deleted'),
    ]:
        model.Session.execute(model.package_table.insert().values(
            id=pkg, name=pkg, title=' ' if pkg == 'unassigned' else pkg.title(),
            owner_org=owner, private=private, type=kind, state=state))
    for package_id, key, value, state in [
        ('private-two', 'title_translated', '{"el":"Ιδιωτικό σύνολο","en":"Private dataset"}', 'active'),
        ('public-one', 'title_translated-el', 'Παλιός τίτλος', 'deleted'),
        ('public-one', 'title_translated-en', 'Public dataset', 'active'),
    ]:
        model.Session.execute(model.package_extra_table.insert().values(
            package_id=package_id, key=key, value=value, state=state))
    full_url = 'https://user:pass@Shared.Example.:8443/files/a%20b.csv?q=hidden&lang=el#data'
    resource_extras = {
        '01': {'name_translated': '{"en": "English file", "el": "Αρχείο"}'},
        '05': {'name_translated': {'el': ' ', 'en': 'Second file'}},
    }
    for rid, pkg, url in [
        ('01', 'private-two', full_url),
        ('02', 'public-one', 'http://shared.example/'),
        ('03', 'public-one', 'http://shared.example/'),
        ('04', 'public-basic', 'https://192.0.2.1/a'),
        ('05', 'private-two', '//[2001:db8::1]/a'),
        ('06', 'unassigned', 'http://shared.example/a'),
        ('07', 'private-two', 'https://omit.example:443/a'),
        ('08', 'private-two', config['ckan.site_url'] + '/resource'),
        ('09', 'private-two', '/relative/path'),
        ('10', 'private-two', 'http://203.0.113.8/a'),
        ('11', 'private-two', 'https://[2001:db8::2]/'),
        ('12', 'service', 'https://service.example'),
        ('13', 'deleted', 'https://deleted.example'),
        ('14', 'public-one', 'https://removed.example'),
    ]:
        model.Session.execute(model.resource_table.insert().values(
            id=rid, name=' ' if rid == '06' else 'Resource ' + rid,
            extras=resource_extras.get(rid), package_id=pkg, url=url, position=int(rid),
            state='deleted' if rid == '14' else 'active'))
    model.Session.commit()

    base = '/report/' + report.REPORT_NAME
    headers = {'Authorization': admin['token']}
    api = '/api/3/action/'
    params = {'id': report.REPORT_NAME}
    data = app.post(api + 'report_data_get', json=params, headers=headers).json['result'][0]
    domains = {r['domain']: r for r in data['domains']}
    assert set(domains) == {'shared.example', '192.0.2.1', '2001:db8::1'}
    shared = domains['shared.example']
    assert (shared['resource_count'], shared['dataset_count'], shared['organization_count']) == (4, 3, 2)
    assert (shared['visibility'], shared['example_visibility']) == ('Δημόσια και ιδιωτικά', 'Ιδιωτικό')
    assert (shared['example_package_id'], shared['example_resource_id']) == ('private-two', '01')
    assert domains['192.0.2.1']['visibility'] == 'Μόνο δημόσια'
    assert domains['2001:db8::1']['visibility'] == 'Μόνο ιδιωτικά'
    assert sum(r['resource_count'] for r in data['table']) == sum(r['resource_count'] for r in domains.values()) == 6

    assert report.REPORT_NAME in app.get('/report', headers=headers).body
    # A cached summary can predate the current download button caption.
    summary_key = report.REPORT_NAME + '?organization=None'
    cached_summary, _ = report_model.DataCache.get(None, summary_key, convert_json=True)
    assert cached_summary['csv_tables']['table']['label'] == 'CSV ανά οργανισμό'
    cached_summary['csv_tables']['table']['label'] = 'Παλαιά ετικέτα CSV'
    report_model.DataCache.set(None, summary_key, cached_summary, convert_json=True)
    model.Session.commit()
    html = BeautifulSoup(app.get(base, headers=headers).body, 'html.parser')
    assert [(card.dt.text.strip(), card.dd.text.strip())
            for card in html.select('.report-summary-totals dl')] == [
        ('Διαφορετικά εξωτερικά domains/IP', '3'),
        ('Πόροι με εξωτερικό URL', '6'),
        ('Datasets με εξωτερικούς πόρους', '4'),
    ]
    assert html.select_one('script[src*="external-resource-pagination"]')
    assert len(html.select('[data-report-pagination]')) == 2
    domain_table = html.select_one('.report-domain-summary table')
    assert {cell.get_text(strip=True): cell['data-sort-value']
            for cell in domain_table.select('td[data-sort-value]')} == {
        'Μόνο δημόσια': '0', 'Δημόσια και ιδιωτικά': '1', 'Μόνο ιδιωτικά': '2',
    }
    link = html.select_one('a[href="https://shared.example:8443/"]')
    assert link['target'] == '_blank' and 'noopener' in link['rel']
    assert html.select_one('a[href="/dataset/private-two/resource/01"]')
    assert html.select_one('a[href="/dataset/private-two"]')
    assert 'q=hidden' not in str(html)
    downloads = {a.text.strip(): a['href'] for a in html.select('a[href]') if 'CSV' in a.text}
    org_csv = csv_rows(app.get(downloads['CSV ανά οργανισμό'], headers=headers))
    assert any(row['Οργανισμός'] == 'Χωρίς οργανισμό' for row in org_csv)
    assert {r['Πόροι με εξωτερικό URL'] for r in org_csv} == {'1', '2', '3'}
    domain_csv = csv_rows(app.get(downloads['CSV ανά domain/IP'], headers=headers))
    assert len(domain_csv) == 3
    assert domain_csv[0]['Διαφορετικοί οργανισμοί'] == '2'
    assert domain_csv[0]['Σύνδεσμος προορισμού'] == shared['origin']
    assert domain_csv[0]['Ορατότητα datasets'] == shared['visibility']
    assert domain_csv[0]['example_package_id'] == 'private-two'

    detail = app.get(base + '/org-two', headers=headers)
    assert 'Ιδιωτικό σύνολο' in detail.body and 'Αρχείο' in detail.body and 'Second file' in detail.body
    detail_html = BeautifulSoup(detail.body, 'html.parser')
    assert not detail_html.select_one('.report-summary-totals')
    assert not detail_html.find('a', href='/dataset/public-one')
    assert detail_html.find('a', string='CSV πόρων οργανισμού')
    dataset_rows = detail_html.select('[data-report-pagination] tbody > tr')
    assert len(dataset_rows) == 1
    assert len(dataset_rows[0].select('details li')) == 2
    assert dataset_rows[0].select_one('details').parent['data-sort-value'] == '2'
    direct_link = detail_html.find('a', href=full_url)
    assert direct_link['target'] == '_blank' and 'noreferrer' in direct_link['rel']
    assert detail_html.find('a', href='//[2001:db8::1]/a')
    assert detail_html.find('a', href='/dataset/private-two/resource/01')
    resources = csv_rows(app.get(base + '/org-two?format=csv', headers=headers))
    assert {r['resource_id'] for r in resources} == {'01', '05'}
    assert {r['Dataset'] for r in resources} == {'Ιδιωτικό σύνολο'}
    assert {r['Πόρος'] for r in resources} == {'Αρχείο', 'Second file'}
    json_rows = app.get(base + '/org-two?format=json', headers=headers).json['table']
    assert [(r['dataset_title'], r['resource_name']) for r in json_rows] == [
        (r['Dataset'], r['Πόρος']) for r in resources]
    assert next(r['URL πόρου'] for r in resources if r['resource_id'] == '01') == full_url
    assert all(r['Ορατότητα dataset'] == 'Ιδιωτικό' for r in resources)
    cache_key = report.REPORT_NAME + '?organization=org-two'
    cached, _ = report_model.DataCache.get('org-two', cache_key, convert_json=True)
    for row in cached['table']:
        del row['resource_url']
    report_model.DataCache.set('org-two', cache_key, cached, convert_json=True)
    model.Session.commit()
    legacy = BeautifulSoup(app.get(base + '/org-two', headers=headers).body, 'html.parser')
    download = legacy.find('a', href='/dataset/private-two/resource/01/download')
    response = app.get(download['href'], headers=headers, follow_redirects=False)
    assert response.status_code == 302
    assert iri_to_uri(response.headers['Location']) == iri_to_uri(full_url)
    [unassigned] = csv_rows(app.get(base + '/~unassigned?format=csv', headers=headers))
    assert (unassigned['Dataset'], unassigned['Πόρος']) == ('unassigned', '06')
    public = csv_rows(app.get(base + '/org-one?format=csv', headers=headers))
    assert {r['package_id']: r['Dataset'] for r in public} == {
        'public-one': 'Public dataset', 'public-basic': 'Public-Basic',
    }
    assert all(r['Πόρος'] == 'Resource ' + r['resource_id'] for r in public)
    empty_csv = app.get(base + '/empty-org?format=csv', headers=headers)
    assert csv_rows(empty_csv) == [] and 'Ορατότητα dataset' in empty_csv.body
    assert app.get(base + '/org-two?format=csv&csv_table=domains', headers=headers).status_code == 400
    assert app.get(base + '?format=csv&csv_table=csv_tables', headers=headers).status_code == 400

    for nonadmin in ({}, {'Authorization': member['token']}):
        assert report.REPORT_NAME not in app.get('/report', headers=nonadmin).body
        for path in (base, base + '/org-two', base + '?format=json', *downloads.values()):
            assert app.get(path, headers=nonadmin).status_code in (401, 403)
        for action in ('report_show', 'report_data_get'):
            assert not app.post(api + action, json=params, headers=nonadmin).json['success']

    empty_summary = dict(cached_summary, table=[], domains=[])
    report_model.DataCache.set(None, summary_key, empty_summary, convert_json=True)
    model.Session.commit()
    empty_html = BeautifulSoup(app.get(base, headers=headers).body, 'html.parser')
    assert [value.text.strip() for value in empty_html.select('.report-summary-totals dd')] == ['0', '0', '0']
