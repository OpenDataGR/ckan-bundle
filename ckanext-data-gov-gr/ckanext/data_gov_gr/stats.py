from __future__ import annotations

import datetime
import json
import logging
from collections.abc import Iterable
from typing import Optional

import sqlalchemy as sa

import ckan.model as model
from ckan.plugins import toolkit as tk

import ckanext.stats.stats as core_stats

log = logging.getLogger(__name__)

# Η default τιμή (86400) ορίζεται μόνο στη δήλωση της ρύθμισης στο plugin.py.
TOTAL_DATASETS_CACHE_TTL_KEY = 'ckanext.data_gov_gr.stats.total_datasets.cache_ttl'


def _total_datasets_cache_key() -> str:
    """
    Κλειδί Redis για τη σειρά του /stats/total-datasets.

    Περιέχει την τρέχουσα εβδομάδα, ώστε στην αλλαγή εβδομάδας να γίνεται νέος
    υπολογισμός (αλλιώς η νέα εβδομάδα θα έλειπε από το γράφημα μέχρι τη λήξη
    του TTL), και έκδοση μορφής (v1) για μελλοντικές αλλαγές της δομής.
    """
    site_id = (tk.config.get('ckan.site_id') or 'default').strip()
    week = core_stats.Stats.get_date_week_started(datetime.date.today()).strftime(core_stats.DATE_FORMAT)
    return f'ckan:{site_id}:ckanext:data_gov_gr:stats:total_datasets:v1:{week}'


def _active_organizations_query(*columns):
    """
    Query στους ενεργούς οργανισμούς, με τα ίδια φίλτρα που εφαρμόζει το organization_list.

    Αντικαθιστά το organization_list(all_fields=True), που κάνει ένα
    organization_show (με αναζήτηση στο Solr για το πλήθος datasets) για κάθε
    οργανισμό, ενώ οι σελίδες στατιστικών χρειάζονται μόνο λίγες στήλες.
    """
    return model.Session.query(*columns).filter(
        model.Group.state == 'active',
        model.Group.is_organization.is_(True),
        model.Group.type == 'organization',
    )


class DataGovStats(core_stats.Stats):

    @classmethod
    def get_num_packages_by_week(cls) -> list[tuple[str, int, int]]:
        """
        Εβδομαδιαία σειρά συνολικού πλήθους πακέτων, με cache στο Redis.

        Η σειρά έχει εβδομαδιαία σημεία και αλλάζει αργά, οπότε σερβίρεται από
        το Redis για ``ckanext.data_gov_gr.stats.total_datasets.cache_ttl``
        δευτερόλεπτα (0 = χωρίς cache). Αν το Redis δεν είναι διαθέσιμο, γίνεται
        κανονικός υπολογισμός χωρίς να σπάει η σελίδα.
        """
        # Δηλωμένη ως int στο plugin.py, άρα το CKAN επιστρέφει ήδη αριθμό.
        ttl = tk.config.get(TOTAL_DATASETS_CACHE_TTL_KEY)
        if not ttl or ttl <= 0:
            return super().get_num_packages_by_week()

        cache_key = _total_datasets_cache_key()
        try:
            from ckan.lib.redis import connect_to_redis
            raw = connect_to_redis().get(cache_key)
            if raw:
                if isinstance(raw, (bytes, bytearray)):
                    raw = raw.decode('utf-8')
                rows = json.loads(raw)
                # Δεχόμαστε μόνο γραμμές (εβδομάδα, πλήθος, σωρευτικό)· αλλιώς
                # ξαναϋπολογίζουμε και αντικαθιστούμε την τιμή.
                if isinstance(rows, list) and rows and all(
                    isinstance(row, list) and len(row) == 3 for row in rows
                ):
                    return [tuple(row) for row in rows]
                log.warning('Μη αναμενόμενη μορφή total_datasets στο Redis (key=%r)· νέος υπολογισμός.', cache_key)
        except Exception:
            log.debug('Αποτυχία ανάγνωσης total_datasets από Redis (key=%r).', cache_key, exc_info=True)

        result = super().get_num_packages_by_week()
        try:
            from ckan.lib.redis import connect_to_redis
            connect_to_redis().setex(cache_key, ttl, json.dumps(result))
        except Exception:
            log.debug('Αποτυχία εγγραφής total_datasets στο Redis (key=%r).', cache_key, exc_info=True)
        return result

    def datasets_by_publisher_type(self) -> list[tuple[str, str, int]]:
        """Return number of datasets per publisher type with both code and label."""
        try:
            vocab_data = tk.get_action('vocabularyadmin_vocabulary_show')({}, {
                'id': 'Publisher type'
            })

            current_lang = tk.h.lang()
            label_field = f'label_{current_lang}'

            uri_to_code_label: dict[str, tuple[str, str]] = {}
            for tag in vocab_data.get('tags', []):
                value_uri = tag.get('value_uri')
                if not value_uri:
                    continue
                code = value_uri.split('/')[-1]
                label = tag.get(label_field) or code
                uri_to_code_label[value_uri] = (code, label)

            # Τύπος εκδότη ανά οργανισμό από το group_extra, με ένα query
            publisher_types = _active_organizations_query(
                model.Group.id, model.GroupExtra.value
            ).join(
                model.GroupExtra, model.GroupExtra.group_id == model.Group.id
            ).filter(
                model.GroupExtra.state == 'active',
                model.GroupExtra.key == 'publishertype',
            )
            org_id_to_type: dict[str, tuple[str, str]] = {}
            for org_id, publisher_type_uri in publisher_types:
                if publisher_type_uri and publisher_type_uri in uri_to_code_label:
                    org_id_to_type[org_id] = uri_to_code_label[publisher_type_uri]

            if not org_id_to_type:
                return []

            search = tk.get_action('package_search')({}, {
                'q': '*:*',
                'fq': 'dataset_type:dataset',
                'rows': 0,
                'facet': 'on',
                'facet.field': ['owner_org'],
                'facet.limit': -1,
                'facet.mincount': 1
            })

            counts_by_type: dict[str, dict[str, int | str]] = {}
            items: Iterable[dict[str, Optional[str]]] = search.get('search_facets', {}).get('owner_org', {}).get('items', [])
            for it in items:
                org_id = it.get('name')
                if not org_id or org_id not in org_id_to_type:
                    continue
                count = int(it.get('count', 0))
                code, label = org_id_to_type[org_id]
                if code in counts_by_type:
                    counts_by_type[code]['count'] = int(counts_by_type[code]['count']) + count  # type: ignore
                else:
                    counts_by_type[code] = {'label': label, 'count': count}

            results = [
                (code, data['label'], int(data['count']))  # type: ignore[arg-type]
                for code, data in counts_by_type.items()
            ]
            return sorted(results, key=lambda x: -x[2])

        except tk.ObjectNotFound:
            return []
        except Exception as e:  # pragma: no cover - defensive
            log.error('Error in datasets_by_publisher_type: %s', e)
            return []

    @classmethod
    def top_package_creators_for_sysadmin(
            cls, limit: int = 10) -> list[tuple[Optional[model.User], int]]:
        """
        Χρήστες με τα περισσότερα δημόσια σύνολα, για τη σελίδα μόνο των sysadmins.

        Από το CKAN 2.11.4 το ``top_package_creators`` του core επιστρέφει κενή
        λίστα όταν ``ckan.auth.public_user_details = false``, ακόμα και για
        sysadmin. Εδώ γίνεται το ίδιο query χωρίς αυτόν τον έλεγχο· το
        ``top_package_creators`` μένει όπως στο core για τις δημόσιες χρήσεις.
        """
        count = sa.func.count(model.Package.creator_user_id)
        userid_count = (
            model.Session.query(model.Package.creator_user_id, count)
            .filter(model.Package.state == 'active')
            .filter(model.Package.private == False)  # noqa: E712
            .group_by(model.Package.creator_user_id)
            .order_by(count.desc())
            .limit(limit)
            .all()
        )
        return [
            (model.Session.query(model.User).get(str(user_id)), num)
            for user_id, num in userid_count
            if user_id
        ]

    def datasets_by_organization(self) -> list[tuple[str, str, int]]:
        """Return number of datasets per organization."""
        try:
            # Τίτλος ανά οργανισμό με ένα query
            org_id_to_title: dict[str, str] = {
                org_id: (title or name)
                for org_id, name, title in _active_organizations_query(
                    model.Group.id, model.Group.name, model.Group.title
                )
            }

            search = tk.get_action('package_search')({}, {
                'q': '*:*',
                'fq': 'dataset_type:dataset',
                'rows': 0,
                'facet': 'on',
                'facet.field': ['owner_org'],
                'facet.limit': -1,
                'facet.mincount': 1
            })

            items: Iterable[dict[str, Optional[str]]] = search.get('search_facets', {}).get('owner_org', {}).get('items', [])
            results: list[tuple[str, str, int]] = []
            for it in items:
                org_id = it.get('name')
                if not org_id:
                    continue
                count = int(it.get('count', 0))
                title = org_id_to_title.get(org_id, org_id)
                results.append((org_id, title, count))

            return sorted(results, key=lambda x: -x[2])

        except tk.ObjectNotFound:
            return []
        except Exception as e:  # pragma: no cover - defensive
            log.error('Error in datasets_by_organization: %s', e)
            return []

    def datasets_vs_services(self) -> dict[str, int]:
        """Return total counts for datasets and data services."""
        try:
            datasets_res = tk.get_action('package_search')({}, {
                'q': '*:*',
                'fq': 'dataset_type:dataset',
                'rows': 0
            })
            services_res = tk.get_action('package_search')({}, {
                'q': '*:*',
                'fq': 'dataset_type:data-service',
                'rows': 0
            })
            return {
                'datasets': int(datasets_res.get('count', 0)),
                'data_services': int(services_res.get('count', 0)),
            }
        except Exception as e:  # pragma: no cover - defensive
            log.error('Error in datasets_vs_services: %s', e)
            return {'datasets': 0, 'data_services': 0}

    def datasets_by_hvd_category(self) -> list[tuple[str, str, int]]:
        """Return number of datasets per High-Value Dataset category with code and label."""
        try:
            current_lang = tk.h.lang()
            label_field = f'label_{current_lang}'

            vocab_data = tk.get_action('vocabularyadmin_vocabulary_show')({}, {
                'id': 'High-value dataset categories'
            })

            results: list[tuple[str, str, int]] = []
            for tag in vocab_data.get('tags', []):
                value_uri = tag.get('value_uri')
                if not value_uri:
                    continue
                code = value_uri.split('/')[-1]
                label = tag.get(label_field) or code

                search_result = tk.get_action('package_search')({}, {
                    'q': f'hvd_category:*{code}*',
                    'fq': 'dataset_type:dataset',
                    'rows': 0
                })
                results.append((code, label, int(search_result.get('count', 0))))

            return sorted(results, key=lambda x: -x[2])
        except tk.ObjectNotFound:
            return []
        except Exception as e:  # pragma: no cover - defensive
            log.error('Error in datasets_by_hvd_category: %s', e)
            return []


# Expose data.gov.gr specific stats on the core Stats class so existing
# endpoints that depend on ``ckanext.stats`` can access them without
# touching core CKAN code.
for _method in (
    'datasets_by_publisher_type',
    'datasets_by_organization',
    'datasets_vs_services',
    'datasets_by_hvd_category',
):
    setattr(core_stats.Stats, _method, getattr(DataGovStats, _method))
