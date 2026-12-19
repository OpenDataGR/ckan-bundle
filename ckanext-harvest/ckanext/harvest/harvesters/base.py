# -*- coding: utf-8 -*-

import logging
import re
import uuid

import sqlalchemy as sa
from sqlalchemy.orm import contains_eager

from ckantoolkit import config

from ckan import plugins as p
from ckan import model
from ckan.model import Session, Package, PACKAGE_NAME_MAX_LENGTH

from ckan.logic.schema import default_create_package_schema
from ckan.lib.navl.validators import ignore_missing, ignore
from ckan.lib.munge import munge_title_to_name, munge_tag

from ckanext.harvest.model import (HarvestObject, HarvestGatherError,
                                   HarvestObjectError, HarvestJob)

from ckan.plugins.core import SingletonPlugin, implements
from ckanext.harvest.interfaces import IHarvester
from ckanext.harvest.logic.schema import unicode_safe


log = logging.getLogger(__name__)


class HarvestPackageOwnershipError(p.toolkit.NotAuthorized):
    """Raised when a harvested dataset cannot be mapped to a trusted package."""


class HarvesterBase(SingletonPlugin):
    '''
    Generic base class for harvesters, providing a number of useful functions.

    A harvester doesn't have to derive from this - it could just have:

        implements(IHarvester)
    '''
    implements(IHarvester)

    config = None

    _user_name = None

    @classmethod
    def _gen_new_name(cls, title, existing_name=None,
                      append_type=None):
        '''
        Returns a 'name' for the dataset (URL friendly), based on the title.

        If the ideal name is already used, it will append a number to it to
        ensure it is unique.

        If generating a new name because the title of the dataset has changed,
        specify the existing name, in case the name doesn't need to change
        after all.

        :param existing_name: the current name of the dataset - only specify
                              this if the dataset exists
        :type existing_name: string
        :param append_type: the type of characters to add to make it unique -
                            either 'number-sequence' or 'random-hex'.
        :type append_type: string
        '''

        # If append_type was given, use it. Otherwise, use the configured default.
        # If nothing was given and no defaults were set, use 'number-sequence'.
        if append_type:
            append_type_param = append_type
        else:
            append_type_param = config.get('ckanext.harvest.default_dataset_name_append',
                                           'number-sequence')

        ideal_name = munge_title_to_name(title)
        ideal_name = re.sub('-+', '-', ideal_name)  # collapse multiple dashes
        return cls._ensure_name_is_unique(ideal_name,
                                          existing_name=existing_name,
                                          append_type=append_type_param)

    @staticmethod
    def _ensure_name_is_unique(ideal_name, existing_name=None,
                               append_type='number-sequence'):
        '''
        Returns a dataset name based on the ideal_name, only it will be
        guaranteed to be different than all the other datasets, by adding a
        number on the end if necessary.

        If generating a new name because the title of the dataset has changed,
        specify the existing name, in case the name doesn't need to change
        after all.

        The maximum dataset name length is taken account of.

        :param ideal_name: the desired name for the dataset, if its not already
                           been taken (usually derived by munging the dataset
                           title)
        :type ideal_name: string
        :param existing_name: the current name of the dataset - only specify
                              this if the dataset exists
        :type existing_name: string
        :param append_type: the type of characters to add to make it unique -
                            either 'number-sequence' or 'random-hex'.
        :type append_type: string
        '''
        ideal_name = ideal_name[:PACKAGE_NAME_MAX_LENGTH]
        if existing_name == ideal_name:
            return ideal_name
        if append_type == 'number-sequence':
            MAX_NUMBER_APPENDED = 999
            APPEND_MAX_CHARS = len(str(MAX_NUMBER_APPENDED))
        elif append_type == 'random-hex':
            APPEND_MAX_CHARS = 5  # 16^5 = 1 million combinations
        else:
            raise NotImplementedError('append_type cannot be %s' % append_type)
        # Find out which package names have been taken. Restrict it to names
        # derived from the ideal name plus and numbers added
        like_q = u'%s%%' % \
            ideal_name[:PACKAGE_NAME_MAX_LENGTH-APPEND_MAX_CHARS]
        name_results = Session.query(Package.name)\
                              .filter(Package.name.ilike(like_q))\
                              .all()
        taken = set([name_result[0] for name_result in name_results])
        if existing_name and existing_name in taken:
            taken.remove(existing_name)
        if ideal_name not in taken:
            # great, the ideal name is available
            return ideal_name
        elif existing_name and existing_name.startswith(ideal_name):
            # the ideal name is not available, but its an existing dataset with
            # a name based on the ideal one, so there's no point changing it to
            # a different number
            return existing_name
        elif append_type == 'number-sequence':
            # find the next available number
            counter = 1
            while counter <= MAX_NUMBER_APPENDED:
                candidate_name = \
                    ideal_name[:PACKAGE_NAME_MAX_LENGTH-len(str(counter))] + \
                    str(counter)
                if candidate_name not in taken:
                    return candidate_name
                counter = counter + 1
            return None
        elif append_type == 'random-hex':
            return ideal_name[:PACKAGE_NAME_MAX_LENGTH-APPEND_MAX_CHARS] + \
                str(uuid.uuid4())[:APPEND_MAX_CHARS]

    _save_gather_error = HarvestGatherError.create
    _save_object_error = HarvestObjectError.create

    def _get_user_name(self):
        '''
        Returns the name of the user that will perform the harvesting actions
        (deleting, updating and creating datasets)

        By default this will be the old 'harvest' user to maintain
        compatibility. If not present, the internal site admin user will be
        used. This is the recommended setting, but if necessary it can be
        overridden with the `ckanext.harvest.user_name` config option:

           ckanext.harvest.user_name = harvest

        '''
        if self._user_name:
            return self._user_name

        config_user_name = config.get('ckanext.harvest.user_name')
        if config_user_name:
            self._user_name = config_user_name
            return self._user_name

        context = {'model': model,
                   'ignore_auth': True,
                   }

        # Check if 'harvest' user exists and if is a sysadmin
        try:
            user_harvest = p.toolkit.get_action('user_show')(
                p.toolkit.fresh_context(context), {'id': 'harvest'})
            if user_harvest['sysadmin']:
                self._user_name = 'harvest'
                return self._user_name
        except p.toolkit.ObjectNotFound:
            pass

        context['defer_commit'] = True  # See ckan/ckan#1714
        self._site_user = p.toolkit.get_action('get_site_user')(
            p.toolkit.fresh_context(context), {})
        self._user_name = self._site_user['name']

        return self._user_name

    def _create_harvest_objects(self, remote_ids, harvest_job):
        '''
        Given a list of remote ids and a Harvest Job, create as many Harvest Objects and
        return a list of their ids to be passed to the fetch stage.

        TODO: Not sure it is worth keeping this function
        '''
        try:
            object_ids = []
            if len(remote_ids):
                for remote_id in remote_ids:
                    # Create a new HarvestObject for this identifier
                    obj = HarvestObject(guid=remote_id, job=harvest_job)
                    obj.save()
                    object_ids.append(obj.id)
                return object_ids
            else:
                self._save_gather_error('No remote datasets could be identified', harvest_job)
        except Exception as e:
            self._save_gather_error('%r' % e.message, harvest_job)

    def _create_or_update_package(self, package_dict, harvest_object,
                                  package_dict_form='rest'):
        '''
        Creates a new package or updates an existing one according to the
        package dictionary provided.

        The package dictionary can be in one of two forms:

        1. 'rest' - as seen on the RESTful API:

                http://datahub.io/api/rest/dataset/1996_population_census_data_canada

           This is the legacy form. It is the default to provide backward
           compatibility.

           * 'extras' is a dict e.g. {'theme': 'health', 'sub-theme': 'cancer'}
           * 'tags' is a list of strings e.g. ['large-river', 'flood']

        2. 'package_show' form, as provided by the Action API (CKAN v2.0+):

               http://datahub.io/api/action/package_show?id=1996_population_census_data_canada

           * 'extras' is a list of dicts
                e.g. [{'key': 'theme', 'value': 'health'},
                        {'key': 'sub-theme', 'value': 'cancer'}]
           * 'tags' is a list of dicts
                e.g. [{'name': 'large-river'}, {'name': 'flood'}]

        Note that the package_dict must contain the remote dataset id.  It may
        be retained when creating a new package, but an existing package is
        selected only through this source and GUID's HarvestObject history.

        If the remote server provides the modification date of the remote
        package, add it to package_dict['metadata_modified'].

        :returns: The same as what import_stage should return. i.e. True if the
                  create or update occurred ok, 'unchanged' if it didn't need
                  updating or False if there were errors.


        TODO: Not sure it is worth keeping this function. If useful it should
        use the output of package_show logic function (maybe keeping support
        for rest api based dicts
        '''
        assert package_dict_form in ('rest', 'package_show')
        try:
            # Change default schema
            schema = default_create_package_schema()
            schema['id'] = [ignore_missing, unicode_safe]
            schema['__junk'] = [ignore]

            # Check API version
            if self.config:
                try:
                    api_version = int(self.config.get('api_version', 2))
                except ValueError:
                    raise ValueError('api_version must be an integer')
            else:
                api_version = 2

            user_name = self._get_user_name()
            context = {
                'model': model,
                'session': Session,
                'user': user_name,
                'api_version': api_version,
                'defer_commit': True,
                'schema': schema,
                'ignore_auth': True,
            }

            if self.config and self.config.get('clean_tags', False):
                tags = package_dict.get('tags', [])
                package_dict['tags'] = self._clean_tags(tags)

            try:
                existing = self._find_existing_package(package_dict, harvest_object)
            except p.toolkit.ObjectNotFound:
                existing = None

            if existing:
                if (existing.get('state') != model.State.DELETED and
                        'metadata_modified' in package_dict and
                        package_dict['metadata_modified'] <= existing.get('metadata_modified')):
                    Session.rollback()
                    return 'unchanged'

                package_dict['id'] = context['id'] = existing['id']
                package_dict['name'] = existing['name']
                for field in p.toolkit.aslist(config.get('ckan.harvest.not_overwrite_fields')):
                    if field in existing:
                        package_dict[field] = existing[field]
                self._prepare_package_write(harvest_object, package_dict, existing)
                new_package = p.toolkit.get_action(
                    'package_update' if package_dict_form == 'package_show'
                    else 'package_update_rest')(context, package_dict)
            else:
                self._bind_dataset_owner_to_source(harvest_object, package_dict)
                self._assert_package_id_available(package_dict.get('id'), harvest_object)

                # Set name for new package to prevent name conflict, see issue #117
                if package_dict.get('name', None):
                    package_dict['name'] = self._gen_new_name(package_dict['name'])
                else:
                    package_dict['name'] = self._gen_new_name(package_dict['title'])

                log.info('Package with GUID %s does not exist, let\'s create it' % harvest_object.guid)
                harvest_object.current = True
                harvest_object.package_id = package_dict['id']
                # Defer constraints and flush so the dataset can be indexed with
                # the harvest object id (on the after_show hook from the harvester
                # plugin)
                harvest_object.add()

                model.Session.execute(
                    sa.text('SET CONSTRAINTS harvest_object_package_id_fkey DEFERRED')
                )
                model.Session.flush()

                new_package = p.toolkit.get_action(
                    'package_create' if package_dict_form == 'package_show'
                    else 'package_create_rest')(context, package_dict)

            self._mark_harvest_object_current(harvest_object, new_package['id'])
            Session.commit()

            return True

        except (HarvestPackageOwnershipError, p.toolkit.ValidationError) as e:
            Session.rollback()
            self._save_object_error(str(e), harvest_object, 'Import')
        except Exception as e:
            Session.rollback()
            log.exception(e)
            self._save_object_error('%r' % e, harvest_object, 'Import')

        return None

    @staticmethod
    def _harvest_source_id(obj):
        source_id = getattr(obj, 'harvest_source_id', None)
        source = getattr(getattr(obj, 'job', None), 'source', None)
        job_source_id = getattr(source, 'id', None)
        if source_id and job_source_id and source_id != job_source_id:
            raise HarvestPackageOwnershipError('Harvest object and job sources disagree')
        return source_id or job_source_id or getattr(getattr(obj, 'source', None), 'id', None)

    def _source_owner_org(self, obj):
        source_id = self._harvest_source_id(obj)
        source = model.Package.get(source_id) if source_id else None
        if not source:
            raise HarvestPackageOwnershipError('Missing harvest source %s' % source_id)
        return source.owner_org

    def _uses_remote_orgs(self, obj):
        return False

    def _assert_source_owner_matches_package(self, obj, package):
        if self._uses_remote_orgs(obj):
            return
        # Πηγή χωρίς οργανισμό αλλάζει μόνο dataset που επίσης δεν έχει οργανισμό.
        owner = self._source_owner_org(obj)
        if 'owner_org' not in package or package['owner_org'] != owner:
            raise HarvestPackageOwnershipError(
                'Cross-organization harvested package ownership denied '
                '(source=%s guid=%s package_id=%s)' %
                (self._harvest_source_id(obj), obj.guid, package.get('id')))

    def _bind_dataset_owner_to_source(self, harvest_object, package_dict):
        if self._uses_remote_orgs(harvest_object):
            return package_dict
        owner = self._source_owner_org(harvest_object)
        if package_dict.get('owner_org') and package_dict['owner_org'] != owner:
            raise HarvestPackageOwnershipError(
                'Remote harvested package organization denied (guid=%s)' % harvest_object.guid)
        if owner:
            package_dict['owner_org'] = owner
        return package_dict

    @staticmethod
    def _expire_package(package_id):
        # Το ORM μπορεί να κρατά παλιά τιμή ακόμη και με FOR UPDATE.
        cached = Session.identity_map.get(sa.orm.util.identity_key(model.Package, package_id))
        if cached is not None:
            Session.expire(cached)

    def _package_show_by_id(self, package_id):
        self._expire_package(package_id)
        context = {'model': model, 'session': Session, 'ignore_auth': True, 'use_cache': False}
        package = p.toolkit.get_action('package_show')(context, {'id': package_id})
        # Το scheming παραλείπει το κενό owner_org· το συμπληρώνει η στήλη της βάσης.
        if 'package' in context:
            package.setdefault('owner_org', context['package'].owner_org)
        return package

    def _source_package_id(self, obj):
        """Το ιστορικό της πηγής καθορίζει ποιο τοπικό dataset μπορεί να αλλάξει."""
        source_id = self._harvest_source_id(obj)
        guid = getattr(obj, 'guid', None)
        if not source_id or not guid:
            raise HarvestPackageOwnershipError('Missing source or GUID for harvest object')
        identity = 'source=%s guid=%s' % (source_id, guid)

        # Το ίδιο το object μετρά μόνο σε επανεισαγωγή αποθηκευμένου current.
        history = Session.query(HarvestObject).filter_by(
            harvest_source_id=source_id, guid=guid)
        if getattr(obj, 'id', None):
            history = history.filter(sa.or_(HarvestObject.id != obj.id,
                                            HarvestObject.current.is_(True)))
        # Current χωρίς package_id (π.χ. μετά από purge) δεν δείχνει σε dataset.
        # Αγνοείται και γίνεται μη current στην επόμενη επιτυχή εισαγωγή.
        # Πολλά current στο ίδιο dataset (παλιοί harvesters) δεν είναι σύγκρουση.
        ids = {row[0] for row in history.filter(HarvestObject.package_id.isnot(None))
               .with_entities(HarvestObject.package_id).distinct().limit(2)}
        if len(ids) > 1:
            # Παλιό διαγραμμένο dataset (π.χ. νέο dataset μετά από διαγραφή, πριν από το
            # OD-875) δεν κάνει αμφίσημο το ιστορικό όταν ένα μόνο dataset είναι current.
            current_ids = {row[0] for row in history.filter(
                HarvestObject.current.is_(True), HarvestObject.package_id.isnot(None))
                .with_entities(HarvestObject.package_id).distinct().limit(2)}
            # Dataset χωρίς γραμμή package ή χωρίς state μετρά ως ενεργό (αμφίσημο).
            if len(current_ids) == 1 and not history.outerjoin(
                    Package, Package.id == HarvestObject.package_id).filter(
                    HarvestObject.package_id.isnot(None),
                    HarvestObject.package_id.notin_(current_ids),
                    Package.state.is_distinct_from('deleted')).with_entities(HarvestObject.id).first():
                ids = current_ids
        # Το package_id του ίδιου του object μετρά στην αμφισημία (π.χ. χειροκίνητη
        # επανεισαγωγή παλιού object), όχι όμως ως απόδειξη ιδιοκτησίας.
        if getattr(obj, 'package_id', None):
            ids.add(obj.package_id)
        if not ids:
            return None
        if len(ids) > 1:
            raise HarvestPackageOwnershipError(
                'Ambiguous harvested package ownership denied (%s)' % identity)

        package_id = ids.pop()
        if not history.filter_by(package_id=package_id).filter(
                sa.or_(HarvestObject.current.is_(True), HarvestObject.state == 'COMPLETE')
        ).with_entities(HarvestObject.id).first():
            raise HarvestPackageOwnershipError(
                'No successful harvested package mapping (%s)' % identity)
        conflict = Session.query(HarvestObject.id).filter(
            HarvestObject.package_id == package_id,
            HarvestObject.current.is_(True),
            sa.or_(HarvestObject.harvest_source_id.is_distinct_from(source_id),
                   HarvestObject.guid.is_distinct_from(guid))).first()
        if conflict:
            raise HarvestPackageOwnershipError(
                'Conflicting harvested package ownership denied (%s)' % identity)
        return package_id

    def _find_existing_package(self, package_dict, harvest_object=None):
        """Μόνο η απουσία ιστορικού επιτρέπει πρώτη εισαγωγή."""
        package_id = self._source_package_id(harvest_object)
        if not package_id:
            raise p.toolkit.ObjectNotFound()
        try:
            package = self._package_show_by_id(package_id)
        except p.toolkit.ObjectNotFound:
            raise HarvestPackageOwnershipError(
                'Source-owned harvested package is missing (%s)' % package_id)
        if package['id'] != package_id or package.get('type') == 'harvest':
            raise HarvestPackageOwnershipError('Invalid harvested package %s' % package_id)
        self._assert_source_owner_matches_package(harvest_object, package)
        return package

    def _lock_package(self, package_id):
        self._expire_package(package_id)
        package = model.Package.get(package_id, for_update=True)
        if not package or package.id != package_id or package.type == 'harvest':
            raise HarvestPackageOwnershipError('Invalid harvested package %s' % package_id)
        return package

    def _prepare_package_write(self, obj, data, existing):
        # Κλείδωμα μετά τα hooks και τις δικτυακές κλήσεις, μέχρι το commit της εγγραφής.
        self._bind_dataset_owner_to_source(obj, data)
        if existing:
            package = self._lock_package(existing['id'])
            self._assert_source_owner_matches_package(
                obj, {'id': package.id, 'owner_org': package.owner_org})
            data['id'] = package.id
            if package.state == 'deleted' and data.get('state', 'active') == 'active':
                self._reactivate_package(package)

    def _assert_package_id_available(self, proposed_id, obj):
        if not proposed_id:
            return
        # Δύο workers δεν πρέπει να περάσουν ταυτόχρονα τον έλεγχο του ίδιου ID.
        Session.execute(sa.text(
            "SELECT pg_advisory_xact_lock(hashtext('ckanext.harvest.package'), hashtext(:id))"
        ), {'id': proposed_id})
        if model.Package.get(proposed_id):
            raise HarvestPackageOwnershipError(
                'Remote package id collision denied (source=%s guid=%s proposed_id=%s)' %
                (self._harvest_source_id(obj), obj.guid, proposed_id))

    def _current_objects(self, obj):
        return Session.query(HarvestObject).filter_by(
            harvest_source_id=self._harvest_source_id(obj), guid=obj.guid, current=True)

    def _mark_harvest_object_current(self, obj, package_id):
        self._current_objects(obj).filter(HarvestObject.id != obj.id).update(
            {'current': False}, synchronize_session=False)
        obj.package_id = package_id
        obj.current = True
        obj.add()

    @staticmethod
    def _reactivate_package(package):
        package.state = model.State.ACTIVE
        # Το package_delete απενεργοποιεί και τη συμμετοχή στον οργανισμό.
        if package.owner_org:
            Session.query(model.Member).filter_by(
                table_name='package', table_id=package.id, capacity='organization',
                group_id=package.owner_org, state=model.State.DELETED,
            ).update({'state': model.State.ACTIVE}, synchronize_session='fetch')
        Session.flush()

    def _delete_source_owned_package(self, obj):
        try:
            current = self._current_objects(obj)
            try:
                package = self._find_existing_package({}, obj)
            except p.toolkit.ObjectNotFound:
                package = None
            if package:
                locked = self._lock_package(package['id'])
                self._assert_source_owner_matches_package(
                    obj, {'id': locked.id, 'owner_org': locked.owner_org})
                count, latest = current.filter_by(package_id=package['id']).with_entities(
                    sa.func.count(HarvestObject.id), sa.func.max(HarvestObject.gathered)).one()
                # Current χωρίς χρόνο συλλογής δεν θεωρείται νεότερο από το αίτημα διαγραφής.
                if not count or (latest is not None and
                                 (obj.gathered is None or latest >= obj.gathered)):
                    raise HarvestPackageOwnershipError('Missing or superseded mapping for delete')
            # Το package_delete κάνει commit. Ενημερώνουμε το ιστορικό στην ίδια συναλλαγή.
            current.update({'current': False}, synchronize_session=False)
            if not package:
                # Η πηγή δεν έχει dataset να διαγράψει (π.χ. μετά από purge).
                # Μένουν μόνο current χωρίς package_id· έγιναν μη current.
                Session.commit()
                return True
            obj.package_id = package['id']
            obj.current = False
            obj.add()
            context = {'model': model, 'session': Session, 'user': self._get_user_name(),
                       'ignore_auth': True}
            p.toolkit.get_action('package_delete')(context, {'id': package['id']})
            return True
        except Exception as e:
            Session.rollback()
            self._save_object_error(str(e) or 'Missing ownership for delete', obj, 'Import')
            return False

    def _clean_tags(self, tags):
        try:
            def _update_tag(tag_dict, key, newvalue):
                # update the dict and return it
                tag_dict[key] = newvalue
                return tag_dict

            # assume it's in the package_show form
            tags = [_update_tag(t, 'name', munge_tag(t['name'])) for t in tags if munge_tag(t['name']) != '']

        except TypeError:  # a TypeError is raised if `t` above is a string
            # REST format: 'tags' is a list of strings
            tags = [munge_tag(t) for t in tags if munge_tag(t) != '']
            tags = list(set(tags))
            return tags

        return tags

    @classmethod
    def last_error_free_job(cls, harvest_job):
        # TODO weed out cancelled jobs somehow.
        # look for jobs with no gather errors
        jobs = (model.Session.query(HarvestJob)
                .filter(HarvestJob.source == harvest_job.source)
                .filter(HarvestJob.gather_started != None)  # noqa: E711
                .filter(HarvestJob.status == 'Finished')
                .filter(HarvestJob.id != harvest_job.id)
                .filter(
            ~sa.exists().where(
                HarvestGatherError.harvest_job_id == HarvestJob.id))
                .outerjoin(HarvestObject,
                           sa.and_(HarvestObject.harvest_job_id == HarvestJob.id,
                                   HarvestObject.current == False,  # noqa: E712
                                   HarvestObject.report_status != 'not modified'))
                .options(contains_eager(HarvestJob.objects))
                .order_by(HarvestJob.gather_started.desc()))
        # now check them until we find one with no fetch/import errors
        # if objects count is 0, job was error free
        for job in jobs:
            if len(job.objects) == 0:
                return job
