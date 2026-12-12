'''
These functions are for use by other extensions for their reports.
'''
from datetime import datetime
import json

import six
from six.moves import cStringIO as StringIO, zip
try:
    from collections import OrderedDict  # from python 2.7
except ImportError:
    from sqlalchemy.util import OrderedDict

import ckan.plugins as p
from ckan.plugins.toolkit import config


def resolve_dataset_title(pkg):
    '''Return the best available title for a dataset, preferring the core title,
    then multilingual variants and finally the dataset name.'''

    def _normalise(value):
        if not value:
            return None

        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            try:
                parsed = json.loads(stripped)
            except ValueError:
                return stripped
            else:
                value = parsed

        if isinstance(value, dict):
            for lang in ('el', 'en'):
                lang_value = value.get(lang)
                if isinstance(lang_value, str):
                    lang_value = lang_value.strip()
                    if lang_value:
                        return lang_value
            for lang_value in value.values():
                if isinstance(lang_value, str):
                    lang_value = lang_value.strip()
                    if lang_value:
                        return lang_value
        return None

    title = (pkg.title or '').strip() if pkg.title else ''
    if title:
        return title

    translations = getattr(pkg, 'title_translated', None)
    resolved = _normalise(translations)
    if resolved:
        return resolved

    extras = getattr(pkg, 'extras', {}) or {}
    for lang in ('el', 'en'):
        resolved = _normalise(extras.get(f'title_translated-{lang}'))
        if resolved:
            return resolved

    resolved = _normalise(extras.get('title_translated'))
    if resolved:
        return resolved

    for key, value in extras.items():
        if key.startswith('title_translated-'):
            resolved = _normalise(value)
            if resolved:
                return resolved

    return pkg.name


def all_organizations(include_none=False):
    '''Yields all the organization names, and also None if requested. Useful
    when assembling option_combinations'''
    from ckan import model
    if include_none:
        yield None
    organizations = model.Session.query(model.Group).\
        filter(model.Group.type == 'organization').\
        filter(model.Group.state == 'active').order_by('name')
    for organization in organizations:
        yield organization.name


def go_down_tree(organization):
    '''Provided with an organization object, it walks down the hierarchy and yields
    each organization, including the one you supply.

    Essentially this is a slower version of Group.get_children_group_hierarchy
    because it returns Group objects, rather than dicts.
    '''
    yield organization
    for child in organization.get_children_groups(type='organization'):
        for grandchild in go_down_tree(child):
            yield grandchild


def filter_by_organizations(query, organization, include_sub_organizations):
    '''Given an SQLAlchemy ORM query object, it returns it filtered by the
    given organization and optionally its sub organizations too.
    '''
    from ckan import model
    if not organization:
        return query
    if isinstance(organization, six.string_types):
        organization = model.Group.get(organization)
        assert organization
    if include_sub_organizations:
        orgs = sorted([x for x in go_down_tree(organization)], key=lambda x: x.name)
        org_ids = [org.id for org in orgs]
        return query.filter(model.Package.owner_org.in_(org_ids))
    else:
        return query.filter(model.Package.owner_org == organization.id)


def dataset_notes(pkg):
    '''Returns a string with notes about the given package. It is
    configurable.'''
    expression = config.get('ckanext-report.notes.dataset')
    if not expression:
        return ''
    return eval(expression, None, {'pkg': pkg, 'asbool': p.toolkit.asbool})


def percent(numerator, denominator):
    '''Ποσοστό με ένα δεκαδικό ψηφίο, ώστε π.χ. το 0,67% να μη φαίνεται 0%.'''
    if denominator == 0:
        return 100 if numerator else 0
    return round((numerator * 100.0) / denominator, 1)


# Κρυφό κλειδί των συγκεντρωτικών αναφορών (μία γραμμή ανά οργανισμό). Ο
# πίνακας της cache μετρά μόνο τα δημόσια σύνολα· εδώ μένουν χωριστά οι
# μετρητές των private, ανά ομάδα permission labels, και προστίθενται κατά την
# προβολή μόνο για όσους χρήστες τα βλέπουν. Δεν φτάνει ποτέ στην έξοδο.
ACCESS_COUNTS_KEY = '_access_counts'


def private_package_labels(pkg):
    '''
    Τα permission labels ενός μη δημόσιου συνόλου, ως ταξινομημένο tuple, ή
    None για δημόσιο σύνολο. Είναι τα labels με τα οποία κρίνει και το
    package_show αν ένας χρήστης βλέπει το σύνολο.
    '''
    if pkg.state == 'active' and not pkg.private:
        return None
    import ckan.lib.plugins as lib_plugins
    return tuple(sorted(
        lib_plugins.get_permission_labels().get_dataset_labels(pkg)))


def add_counts(target, counts):
    '''Προσθέτει στο target (επιτόπου) τους αριθμητικούς μετρητές του counts.'''
    for key, value in counts.items():
        target[key] = target.get(key, 0) + value
    return target


def access_counts_entry(organization_title, public_counts, private_counts,
                        position=None):
    '''
    Εγγραφή οργανισμού για το ACCESS_COUNTS_KEY. Το private_counts είναι dict
    labels -> μετρητές· το position είναι η θέση στον πίνακα για οργανισμό
    χωρίς δημόσια σύνολα (μόνο όταν η αναφορά δεν ταξινομεί ξανά τον πίνακα).
    '''
    entry = {
        'organization_title': organization_title,
        'public': public_counts,
        'private': [{'labels': list(labels), 'counts': counts}
                    for labels, counts in private_counts.items()],
    }
    if position is not None:
        entry['position'] = position
    return entry


def user_access_labels(context):
    '''
    Τα permission labels του χρήστη του context, ή None όταν ο χρήστης βλέπει
    όλα τα σύνολα (sysadmin ή ignore_auth).

    Είναι ο κανόνας του package_show του core. Τα plugins που αλλάζουν εδώ το
    package_show auth (π.χ. showcase) αφορούν τύπους που οι αναφορές δεν
    μετρούν.
    '''
    from ckan import model
    import ckan.lib.plugins as lib_plugins

    context = context or {}
    if context.get('ignore_auth'):
        return None
    user_obj = context.get('auth_user_obj')
    if user_obj is None and context.get('user'):
        user_obj = model.User.get(context['user'])
    if user_obj is None or getattr(user_obj, 'is_anonymous', False):
        return {'public'}
    if user_obj.sysadmin:
        return None
    return set(lib_plugins.get_permission_labels()
               .get_user_dataset_labels(user_obj))


def merge_visible_private_counts(data, context, build_row, build_summary,
                                 sort_key=None):
    '''
    Συγκεντρωτικές αναφορές: προσθέτει στις γραμμές των οργανισμών τους
    μετρητές των private συνόλων που βλέπει ο χρήστης και ξαναϋπολογίζει τα
    σύνολα της αναφοράς. Αφαιρεί πάντα το ACCESS_COUNTS_KEY από τα data.

    build_row(organization_name, organization_title, counts): η γραμμή του
    οργανισμού από τους μετρητές του.
    build_summary(totals, table): dict με τα συνολικά πεδία της αναφοράς.
    sort_key: η ταξινόμηση του πίνακα· χωρίς αυτήν, οι νέες γραμμές μπαίνουν
    στη θέση (position) που είχαν κατά την παραγωγή.
    '''
    access_counts = data.pop(ACCESS_COUNTS_KEY, None)
    organizations = (access_counts or {}).get('organizations') or {}
    if not organizations:
        return data

    user_labels = user_access_labels(context)
    totals = dict(access_counts.get('totals') or {})
    table = data.get('table') or []
    row_index = dict((row.get('organization_name'), i)
                     for i, row in enumerate(table))
    new_rows = []
    changed = False
    for organization_name, entry in organizations.items():
        visible = [bucket['counts'] for bucket in entry.get('private', [])
                   if user_labels is None or
                   user_labels.intersection(bucket['labels'])]
        if not visible:
            continue
        counts = dict(entry.get('public') or {})
        for bucket_counts in visible:
            add_counts(counts, bucket_counts)
            add_counts(totals, bucket_counts)
        row = build_row(organization_name, entry['organization_title'], counts)
        changed = True
        if organization_name in row_index:
            table[row_index[organization_name]] = row
        else:
            new_rows.append((entry.get('position', len(table)), row))

    if not changed:
        return data
    # Οι θέσεις αφορούν τον πίνακα χωρίς τις νέες γραμμές, οπότε κάθε
    # προηγούμενη εισαγωγή μετατοπίζει τις επόμενες κατά μία
    for offset, (position, row) in enumerate(
            sorted(new_rows, key=lambda item: item[0])):
        table.insert(position + offset, row)
    if sort_key is not None:
        table.sort(key=sort_key)
    data['table'] = table
    data.update(build_summary(totals, table))
    return data


def make_csv_from_dicts(rows, columns=None):
    import csv

    csvout = StringIO()

    # Προσθήκη BOM για σωστή εμφάνιση των Ελληνικών στο Excel
    csvout.write('\N{BOM}')

    csvwriter = csv.writer(
        csvout,
        dialect='excel',
        quoting=csv.QUOTE_NONNUMERIC
    )
    if columns is None:
        headers_ordered = list(OrderedDict.fromkeys(key for row in rows for key in row))
        csvwriter.writerow(headers_ordered)
    else:
        headers_ordered = list(columns)
        csvwriter.writerow([columns[key] for key in headers_ordered])
    for row in rows:
        items = []
        for header in headers_ordered:
            item = row.get(header, 'no record')
            if isinstance(item, datetime):
                item = item.strftime('%Y-%m-%d %H:%M')
            elif isinstance(item, (int, float, list, tuple)):
                item = six.text_type(item)
            elif item is None:
                item = ''
            else:
                item = str(item)
            items.append(item)
        try:
            csvwriter.writerow(items)
        except Exception as e:
            raise Exception("%s: %s, %s" % (e, row, items))
    csvout.seek(0)
    return csvout.read()


def ensure_data_is_dicts(data):
    '''Ensure that the data is a list of dicts, rather than a list of tuples
    with column names, as sometimes is the case. Changes it in place'''
    if data['table'] and isinstance(data['table'][0], (list, tuple)):
        new_data = []
        columns = data['columns']
        for row in data['table']:
            new_data.append(OrderedDict(zip(columns, row)))
        data['table'] = new_data
        del data['columns']


def anonymise_user_names(data, organization=None):
    '''Ensure any columns with names in are anonymised, unless the current user
    has privileges.

    NB this is only enabled for data.gov.uk - it is custom functionality.
    '''
    try:
        import ckanext.dgu.lib.helpers as dguhelpers
    except ImportError:
        # If this is not DGU then cannot do the anonymization
        return
    column_names = data['table'][0].keys() if data['table'] else []
    for col in column_names:
        if col.lower() in ('user', 'username', 'user name', 'author'):
            for row in data['table']:
                row[col] = dguhelpers.user_link_info(
                    row[col], organization=organization)[0]


def filter_datasets_only(query):
    '''Filter query to exclude showcases and other non-dataset types'''
    from ckan import model

    # Exclude only the types that can interfere with reports
    # (showcases, data-services, decisions have resources that can affect reporting)
    # Also exclude harvest sources which are not real datasets
    query = query.filter(~model.Package.type.in_(['showcase', 'data-service', 'decision', 'harvest']))

    return query


def _looks_like_dataset_row(row):
    # some reports store the dataset identifier under `name`, which
    # may clash with other report tables (eg organization summaries).
    return any(
        key in row
        for key in (
            'title',
            'dataset_title',
            'package_title',
            'notes',
            'dataset_notes',
            'frequency',
            'status',
            'resource_id',
            'resource_url',
            'created',
        )
    )


def _extract_package_id_from_report_row(row):
    if not isinstance(row, dict):
        return None

    # Prefer explicit dataset/package identifiers. Avoid generic `id` because
    # many report tables contain non-dataset IDs and we'd risk filtering out
    # unrelated rows.
    for key in ('dataset_name', 'package_name', 'package_id'):
        value = row.get(key)
        if isinstance(value, six.string_types) and value:
            return value

    for key in ('package', 'dataset'):
        value = row.get(key)
        if isinstance(value, dict):
            for subkey in ('id', 'name'):
                subval = value.get(subkey)
                if isinstance(subval, six.string_types) and subval:
                    return subval
        elif isinstance(value, six.string_types) and value:
            return value

    value = row.get('name')
    if isinstance(value, six.string_types) and value and _looks_like_dataset_row(row):
        return value

    return None


def _apply_post_access_filter(report, data, context):
    if not report:
        return data
    post_access_filter = getattr(report, 'post_access_filter', None)
    if not callable(post_access_filter):
        return data
    try:
        maybe_data = post_access_filter(data, context)
    except Exception:
        return data
    return maybe_data if maybe_data is not None else data


def _load_report_packages(package_refs, chunk_size=500):
    '''
    Φορτώνει με λίγα queries τα σύνολα του πίνακα (με id ή name), αντί για ένα
    ή δύο SQL ανά γραμμή μέσα από το Package.get του package_show auth.
    Επιστρέφει dict ref -> Package· όπως στο Package.get, το id έχει
    προτεραιότητα έναντι του name.
    '''
    from ckan import model

    refs = list(package_refs)
    packages = {}
    for i in range(0, len(refs), chunk_size):
        chunk = refs[i:i + chunk_size]
        query = model.Session.query(model.Package).filter(
            model.Package.id.in_(chunk) | model.Package.name.in_(chunk))
        for package in query:
            packages.setdefault(package.name, package)
            packages[package.id] = package
    return packages


def _needs_post_access_filter(data):
    # Οι συγκεντρωτικές αναφορές με μετρητές private χρειάζονται τον post
    # filter, ακόμη κι όταν δεν κόπηκε καμία γραμμή
    return bool(data.get('_requires_post_access_filter') or
                ACCESS_COUNTS_KEY in data)


def filter_report_data_by_package_show_access(data, context, report=None):
    '''
    Filters report rows that reference datasets, keeping only rows
    for datasets the current user is allowed to `package_show`.

    This is applied at request-time (after pulling cached report data) so that
    private dataset details do not leak to unauthorized users via reports.
    '''
    filtered = data
    try:
        filtered = _filter_report_rows_by_package_show_access(
            data, context, report=report)
    finally:
        # Οι μετρητές των private δεν βγαίνουν ποτέ στην έξοδο, ακόμη κι αν
        # ο post filter δεν έτρεξε ή απέτυχε· τότε μένουν μόνο τα δημόσια
        for item in (data, filtered):
            if isinstance(item, dict):
                item.pop(ACCESS_COUNTS_KEY, None)
    return filtered


def _filter_report_rows_by_package_show_access(data, context, report=None):
    if not isinstance(data, dict) or 'table' not in data:
        return data

    if context is None:
        context = {}

    # Some reports store tuples + `columns`. Normalize first.
    ensure_data_is_dicts(data)

    table = data.get('table')
    if not isinstance(table, list) or not table:
        if _needs_post_access_filter(data):
            return _apply_post_access_filter(report, data, context)
        return data

    try:
        import ckan.authz as authz
        import ckan.lib.plugins as lib_plugins
        import ckan.logic as logic
        import ckan.logic.auth.get as core_auth_get
        from ckan.plugins import toolkit
    except Exception:
        # If CKAN isn't fully available (eg during imports), avoid breaking.
        return data

    package_refs = [_extract_package_id_from_report_row(row) for row in table]
    packages = _load_report_packages(set(filter(None, package_refs)))
    # Με το package_show auth του core το αποτέλεσμα εξαρτάται μόνο από τα
    # permission labels του συνόλου (όπως και στο package_search), οπότε αρκεί
    # ένας έλεγχος ανά ομάδα labels αντί για έναν ανά σύνολο (κάθε έλεγχος
    # συνδεδεμένου χρήστη τρέχει το organization_list_for_user). Αν κάποιο
    # plugin αλλάζει το package_show auth, ο έλεγχος γίνεται ανά σύνολο.
    auth_functions = getattr(authz, '_AuthFunctions', None)
    group_by_labels = (auth_functions is not None and
                       auth_functions.get('package_show') is core_auth_get.package_show)
    permission_labels = lib_plugins.get_permission_labels()

    filtered = []
    package_access_cache = {}
    for row, package_id in zip(table, package_refs):
        if not package_id:
            filtered.append(row)
            continue
        package = packages.get(package_id)
        access_key = package_id if package is None else package.id
        is_label_group = False
        if package is not None and group_by_labels:
            try:
                access_key = tuple(sorted(permission_labels.get_dataset_labels(package)))
                is_label_group = True
            except Exception:
                # Χωρίς labels ο έλεγχος γίνεται μόνο για αυτό το σύνολο
                pass
        cached_access = package_access_cache.get(access_key)
        if cached_access is True:
            filtered.append(row)
            continue
        if cached_access is False:
            continue
        try:
            if hasattr(toolkit, 'fresh_context'):
                action_context = toolkit.fresh_context(context)
            else:
                action_context = dict(context)
            # Με το id το Package.get βρίσκει το ήδη φορτωμένο σύνολο χωρίς SQL
            logic.check_access('package_show', action_context,
                               {'id': package.id if package is not None else package_id})
        except toolkit.NotAuthorized:
            package_access_cache[access_key] = False
            continue
        except Exception:
            # Treat unexpected failures (eg deleted datasets) as not visible.
            # Δεν αποθηκεύεται για όλη την ομάδα labels, ώστε ένα απρόσμενο
            # σφάλμα να κρύβει μόνο αυτή τη γραμμή
            if not is_label_group:
                package_access_cache[access_key] = False
            continue
        package_access_cache[access_key] = True
        filtered.append(row)

    was_filtered = len(filtered) != len(table)
    data['table'] = filtered
    if was_filtered:
        data['access_filtered'] = True
    if was_filtered or _needs_post_access_filter(data):
        data = _apply_post_access_filter(report, data, context)
    return data
