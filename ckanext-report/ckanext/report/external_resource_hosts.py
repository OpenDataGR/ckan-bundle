"""External destinations of resource URLs in active CKAN datasets."""
import json
import re
from collections import OrderedDict, defaultdict
from urllib.parse import urlsplit

from ckan import model
from ckan.common import aslist, config
from ckanext.report import lib
from ckanext.report.contact_email_report import sysadmin_only
from ckanext.report.helpers import chunks


REPORT_NAME = 'external-resource-hosts'
EXCLUSIONS = 'ckanext.report.external_resource_hosts.excluded_hosts'
LINK_SCHEMES = ('http', 'https', 'ftp', 'ftps', 'sftp')
# "~" cannot occur in a CKAN organization name.
UNASSIGNED = '~unassigned'

ORG_COLUMNS = {
    'organization_title': 'Οργανισμός',
    'resource_count': 'Πόροι με εξωτερικό URL',
    'dataset_count': 'Διαφορετικά datasets',
    'host_count': 'Διαφορετικά domains/IP',
}
HOST_COLUMNS = {
    'domain': 'Domain/IP',
    'origin': 'Σύνδεσμος προορισμού',
    'resource_count': 'Πόροι',
    'dataset_count': 'Διαφορετικά datasets',
    'organization_count': 'Διαφορετικοί οργανισμοί',
    'visibility': 'Ορατότητα datasets',
    'example_resource_id': 'example_resource_id',
    'example_package_id': 'example_package_id',
    'example_visibility': 'Ορατότητα ενδεικτικού dataset',
}
RESOURCE_COLUMNS = {
    'dataset_title': 'Dataset',
    'package_id': 'package_id',
    'dataset_visibility': 'Ορατότητα dataset',
    'resource_name': 'Πόρος',
    'resource_id': 'resource_id',
    'resource_url': 'URL πόρου',
    'domain': 'Domain/IP',
    'origin': 'Σύνδεσμος προορισμού',
}


def _host_key(host):
    return host.strip('[]').rstrip('.').lower()


def _destination(url):
    """Return a host and a navigable origin; never retain userinfo or a URL path."""
    try:
        parts = urlsplit((url or '').strip())
        host = _host_key(parts.hostname or '')
        port = parts.port
    except ValueError:
        return None
    if ':' in host:  # urlsplit validates bracketed IPv6 literals
        authority = '[' + host + ']'
    elif '.' in host and re.fullmatch(r'[\w.-]+', host):
        authority = host
    else:
        return None
    if port is not None:
        authority += ':' + str(port)
    scheme = parts.scheme if parts.scheme in LINK_SCHEMES else 'https'
    return host, f'{scheme}://{authority}/'


def _resource_link(url):
    """Keep the original spelling, escaping, query and fragment of navigable resource URLs."""
    url = url.strip()
    if url.startswith('//') or url.partition(':')[0].lower() in LINK_SCHEMES:
        return url
    return None


def _translated_label(extras, field):
    """Read Fluent's language map and older per-language extra fields."""
    prefix = field + '-'
    by_language = {key[len(prefix):]: text for key, text in extras.items()
                   if key.startswith(prefix)}
    packed = extras.get(field)
    if isinstance(packed, str):
        try:
            packed = json.loads(packed)
        except ValueError:
            # Fluent also accepts legacy plain text in a translated field.
            if packed.lstrip().startswith(('{', '[')):
                packed = None
    if isinstance(packed, dict):
        by_language.update({lang: text for lang, text in packed.items()
                            if isinstance(text, str) and text.strip()})
    for lang in ('el', 'en', *sorted(by_language)):
        text = by_language.get(lang)
        if isinstance(text, str) and text.strip():
            return text.strip()
    return packed.strip() if isinstance(packed, str) else ''


def _translated_dataset_titles(package_ids):
    extra = model.PackageExtra
    extras_by_package = defaultdict(dict)
    for ids in chunks(list(package_ids), 500):
        query = model.Session.query(extra.package_id, extra.key, extra.value).filter(
            extra.package_id.in_(ids), extra.state == 'active',
            (extra.key == 'title_translated') | extra.key.startswith('title_translated-', autoescape=True))
        for package_id, key, value in query:
            extras_by_package[package_id][key] = value
    return {package_id: _translated_label(extras, 'title_translated')
            for package_id, extras in extras_by_package.items()}


def _external_resources(organization):
    excluded = {_host_key(value) for value in aslist(config.get(EXCLUSIONS))}
    excluded.add(_host_key(urlsplit(config['ckan.site_url']).hostname or ''))

    r, p, g = model.Resource, model.Package, model.Group
    query = model.Session.query(
        r.id.label('resource_id'), r.name.label('resource_name'), r.url,
        p.id.label('package_id'), p.title.label('dataset_title'), p.name.label('dataset_name'),
        p.private, g.name.label('organization_name'), g.title.label('organization_title')
    ).select_from(r).join(p, p.id == r.package_id).outerjoin(g, g.id == p.owner_org).filter(
        r.state == 'active', p.state == 'active', p.type == 'dataset')
    if organization is not None:
        query = query.add_columns(r.extras.label('resource_extras'))
    if organization == UNASSIGNED:
        query = query.filter(g.id.is_(None))
    elif organization is not None:
        query = query.filter(g.name == organization)

    for row in query.yield_per(1000):
        destination = _destination(row.url)
        if destination and destination[0] not in excluded:
            yield row, destination[0], destination[1]


def _index(resources):
    organizations, hosts = {}, {}
    for row, host, origin in resources:
        org = row.organization_name or UNASSIGNED
        if org not in organizations:
            organizations[org] = {
                'organization_name': org,
                'organization_title': row.organization_title or row.organization_name or 'Χωρίς οργανισμό',
                'resource_count': 0, 'datasets': set(), 'hosts': set(),
            }
        organization = organizations[org]
        organization['resource_count'] += 1
        organization['datasets'].add(row.package_id)
        organization['hosts'].add(host)

        visibility = 'Μόνο ιδιωτικά' if row.private else 'Μόνο δημόσια'
        if host not in hosts:
            hosts[host] = {
                'domain': host, 'visibility': visibility,
                'resource_count': 0, 'datasets': set(), 'organizations': set(),
            }
        entry = hosts[host]
        entry['resource_count'] += 1
        entry['datasets'].add(row.package_id)
        if entry['visibility'] != visibility:
            entry['visibility'] = 'Δημόσια και ιδιωτικά'
        if row.organization_name:
            entry['organizations'].add(org)
        if 'example_resource_id' not in entry or row.resource_id < entry['example_resource_id']:
            entry.update(
                example_resource_id=row.resource_id, example_package_id=row.package_id,
                example_visibility='Ιδιωτικό' if row.private else 'Δημόσιο', origin=origin,
            )

    for entry in organizations.values():
        entry['dataset_count'] = len(entry.pop('datasets'))
        entry['host_count'] = len(entry.pop('hosts'))
    for entry in hosts.values():
        entry['dataset_count'] = len(entry.pop('datasets'))
        entry['organization_count'] = len(entry.pop('organizations'))
    return {
        'table': sorted(organizations.values(), key=lambda r: (
            -r['resource_count'], r['organization_title'], r['organization_name'])),
        'domains': sorted(hosts.values(), key=lambda r: (-r['resource_count'], r['domain'])),
        'csv_tables': {
            'table': {'label': 'CSV ανά οργανισμό', 'columns': ORG_COLUMNS},
            'domains': {'label': 'CSV ανά domain/IP', 'columns': HOST_COLUMNS},
        },
    }


def generate(organization=None):
    resources = _external_resources(organization)
    if organization is None:
        return _index(resources)
    rows = [
        dict(package_id=row.package_id, dataset_title=(row.dataset_title or '').strip() or row.dataset_name,
             dataset_visibility='Ιδιωτικό' if row.private else 'Δημόσιο', resource_id=row.resource_id,
             resource_name=(_translated_label(row.resource_extras or {}, 'name_translated')
                            or (row.resource_name or '').strip() or row.resource_id),
             resource_url=_resource_link(row.url),
             domain=host, origin=origin)
        for row, host, origin in resources
    ]
    titles = _translated_dataset_titles({row['package_id'] for row in rows})
    for row in rows:
        row['dataset_title'] = titles.get(row['package_id']) or row['dataset_title']
    rows.sort(key=lambda r: (r['dataset_title'], r['package_id'], r['resource_name'], r['resource_id']))
    return {'table': rows, 'csv_tables': {'table': {'label': 'CSV πόρων οργανισμού', 'columns': RESOURCE_COLUMNS}}}


def option_combinations():
    for organization in lib.all_organizations(include_none=True):
        yield {'organization': organization}
    yield {'organization': UNASSIGNED}


report_info = {
    'name': REPORT_NAME,
    'title': 'Εξωτερικοί προορισμοί πόρων',
    'description': 'Πόροι δημόσιων και ιδιωτικών datasets με εξωτερικό URL, ανά οργανισμό και ανά domain ή IP.',
    'option_defaults': OrderedDict(organization=None),
    'option_combinations': option_combinations,
    'generate': generate,
    'authorize': sysadmin_only,
    'template': 'report/external-resource-hosts.html',
}
