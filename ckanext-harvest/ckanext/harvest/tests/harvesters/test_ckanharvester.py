from __future__ import absolute_import
import copy
from uuid import uuid4

import json
try:
    from unittest.mock import patch, MagicMock, Mock
except ImportError:
    from mock import patch, MagicMock, Mock
import pytest
import sqlalchemy as sa
from requests.exceptions import HTTPError, RequestException

from ckantoolkit.tests.helpers import call_action
from ckantoolkit.tests.factories import Dataset, Organization, Group
from ckan import model
from ckan.plugins import toolkit

from ckanext.harvest.harvesters.ckanharvester import ContentFetchError
from ckanext.harvest.tests.factories import (HarvestSourceObj, HarvestJobObj,
                                             HarvestObjectObj)
from ckanext.harvest.tests.lib import run_harvest
import ckanext.harvest.model as harvest_model
from ckanext.harvest.harvesters.base import HarvesterBase, HarvestPackageOwnershipError
from ckanext.harvest.harvesters.ckanharvester import CKANHarvester

from . import mock_ckan

# Start CKAN-alike server we can test harvesting against it
mock_ckan.serve()


def was_last_job_considered_error_free():
    last_job = model.Session.query(harvest_model.HarvestJob) \
                    .order_by(harvest_model.HarvestJob.created.desc()) \
                    .first()
    job = MagicMock()
    job.source = last_job.source
    job.id = ''
    return bool(HarvesterBase.last_error_free_job(job))


@pytest.mark.ckan_config(
    'ckan.plugins', 'harvest ckan_harvester test_harvester')
@pytest.mark.usefixtures('with_plugins', 'clean_db', 'clean_index')
class TestCkanHarvester(object):

    def test_gather_normal(self):
        source = HarvestSourceObj(url='http://localhost:%s/' % mock_ckan.PORT)
        job = HarvestJobObj(source=source)

        harvester = CKANHarvester()
        obj_ids = harvester.gather_stage(job)

        assert job.gather_errors == []
        assert isinstance(obj_ids, list)
        assert len(obj_ids) == len(mock_ckan.DATASETS)
        harvest_object = harvest_model.HarvestObject.get(obj_ids[0])
        assert harvest_object.guid == mock_ckan.DATASETS[0]['id']
        assert json.loads(harvest_object.content) == mock_ckan.DATASETS[0]

    def test_fetch_normal(self):
        source = HarvestSourceObj(url='http://localhost:%s/' % mock_ckan.PORT)
        job = HarvestJobObj(source=source)
        harvest_object = HarvestObjectObj(
            guid=mock_ckan.DATASETS[0]['id'],
            job=job,
            content=json.dumps(mock_ckan.DATASETS[0]))

        harvester = CKANHarvester()
        result = harvester.fetch_stage(harvest_object)

        assert harvest_object.errors == []
        assert result is True

    def test_import_normal(self):
        org = Organization()
        harvest_object = HarvestObjectObj(
            guid=mock_ckan.DATASETS[0]['id'],
            content=json.dumps(mock_ckan.DATASETS[0]),
            job__source__owner_org=org['id'])

        harvester = CKANHarvester()
        result = harvester.import_stage(harvest_object)

        assert harvest_object.errors == []
        assert result is True
        assert harvest_object.package_id
        dataset = model.Package.get(harvest_object.package_id)
        assert dataset.name == mock_ckan.DATASETS[0]['name']

    def test_import_rejects_remote_id_guid_mismatch(self):
        remote_package = copy.deepcopy(mock_ckan.DATASETS[0])
        remote_package['id'] = 'different-remote-id'
        harvest_object = HarvestObjectObj(
            guid='expected-remote-id',
            content=json.dumps(remote_package))

        result = CKANHarvester().import_stage(harvest_object)

        assert result is False
        assert harvest_object.package_id is None
        assert len(harvest_object.errors) == 1
        assert 'mismatch denied' in harvest_object.errors[0].message

    def test_import_rejects_collision_with_manual_dataset(self):
        manual_dataset = Dataset(
            name='manual-dataset',
            title='Manual dataset')
        remote_package = copy.deepcopy(mock_ckan.DATASETS[0])
        remote_package.update({
            'id': manual_dataset['id'],
            'name': 'remote-collision',
            'title': 'Remote collision attempt',
        })
        harvest_object = HarvestObjectObj(
            guid=manual_dataset['id'],
            content=json.dumps(remote_package))

        result = CKANHarvester().import_stage(harvest_object)

        assert result is None
        assert harvest_object.package_id is None
        assert len(harvest_object.errors) == 1
        assert 'collision denied' in harvest_object.errors[0].message
        assert model.Package.get(manual_dataset['id']).title == 'Manual dataset'

    def test_import_rejects_cross_source_package_collision(self):
        org = Organization()
        source_a = HarvestSourceObj(owner_org=org['id'])
        job_a = HarvestJobObj(source=source_a)
        first_object = HarvestObjectObj(
            guid=mock_ckan.DATASETS[0]['id'],
            content=json.dumps(mock_ckan.DATASETS[0]),
            job=job_a)

        assert CKANHarvester().import_stage(first_object) is True
        package_id = first_object.package_id

        remote_package = copy.deepcopy(mock_ckan.DATASETS[0])
        remote_package['title'] = 'Cross-source overwrite attempt'
        source_b = HarvestSourceObj(owner_org=org['id'])
        second_object = HarvestObjectObj(
            guid=remote_package['id'],
            content=json.dumps(remote_package),
            job=HarvestJobObj(source=source_b))

        result = CKANHarvester().import_stage(second_object)

        assert result is None
        assert second_object.package_id is None
        assert len(second_object.errors) == 1
        assert 'collision denied' in second_object.errors[0].message
        assert model.Package.get(package_id).title != remote_package['title']

    def test_import_updates_only_the_same_source_guid_history(self):
        org = Organization()
        source_a = HarvestSourceObj(owner_org=org['id'])
        job_a = HarvestJobObj(source=source_a)
        first_object = HarvestObjectObj(
            guid=mock_ckan.DATASETS[0]['id'],
            content=json.dumps(mock_ckan.DATASETS[0]),
            job=job_a)
        harvester = CKANHarvester()
        assert harvester.import_stage(first_object) is True

        other_package = Dataset(name='other-source-dataset')
        source_b = HarvestSourceObj(owner_org=org['id'])
        job_b = HarvestJobObj(source=source_b)
        other_source_object = HarvestObjectObj(
            guid=first_object.guid,
            package_id=other_package['id'],
            job=job_b)
        other_source_object.current = True
        other_source_object.save()

        updated_package = copy.deepcopy(mock_ckan.DATASETS[0])
        updated_package['title'] = 'Safely updated title'
        updated_package['metadata_modified'] = '2050-05-09T22:00:01.486366'
        new_object = HarvestObjectObj(
            guid=first_object.guid,
            content=json.dumps(updated_package),
            job=job_a)

        assert harvester.import_stage(new_object) is True
        model.Session.refresh(first_object)
        model.Session.refresh(other_source_object)

        assert new_object.package_id == first_object.package_id
        assert first_object.current is False
        assert other_source_object.current is True

    @pytest.mark.parametrize("mode", [None, "invalid", "only_local", "create"])
    def test_remote_orgs_never_bypasses_source_mapping(self, mode):
        source = HarvestSourceObj(owner_org=Organization()['id'], source_type='ckan',
                                  config=json.dumps({'remote_orgs': mode}))
        dataset = Dataset(owner_org=Organization()['id'])
        obj = HarvestObjectObj(job=HarvestJobObj(source=source), guid='owned',
                               package_id=dataset['id'])
        obj.current = True
        obj.save()
        harvester = CKANHarvester()
        if mode in ('only_local', 'create'):
            assert harvester._find_existing_package({}, obj)['id'] == dataset['id']
        else:
            with pytest.raises(HarvestPackageOwnershipError, match='Cross-organization'):
                harvester._find_existing_package({}, obj)

        other = HarvestObjectObj(guid='other', package_id=dataset['id'])
        other.current = True
        other.save()
        with pytest.raises(HarvestPackageOwnershipError, match='Conflicting'):
            harvester._find_existing_package({}, obj)
        assert other.current

    def test_delete_preserves_transferred_dataset_and_current(self):
        source = HarvestSourceObj(owner_org=Organization()['id'], source_type='ckan')
        dataset = Dataset(owner_org=Organization()['id'])
        job = HarvestJobObj(source=source)
        previous = HarvestObjectObj(job=job, guid='owned', package_id=dataset['id'])
        previous.current = True
        previous.save()
        obj = HarvestObjectObj(job=job, guid='owned', package_id=dataset['id'])

        assert CKANHarvester()._delete_source_owned_package(obj) is False
        model.Session.refresh(previous)
        assert previous.current
        assert model.Package.get(dataset['id']).state == 'active'
        assert 'Cross-organization' in obj.errors[0].message

    def test_duplicate_current_same_mapping_is_consolidated(self):
        org = Organization()
        job = HarvestJobObj(source=HarvestSourceObj(owner_org=org['id']))
        dataset = Dataset(owner_org=org['id'])
        for _ in range(2):
            old = HarvestObjectObj(job=job, guid='same', package_id=dataset['id'])
            old.current = True
            old.save()
        obj = HarvestObjectObj(job=job, guid='same')
        harvester = CKANHarvester()
        existing = harvester._find_existing_package({}, obj)
        assert existing['id'] == dataset['id']
        harvester._mark_harvest_object_current(obj, existing['id'])
        model.Session.flush()
        assert harvester._current_objects(obj).one().id == obj.id

    def test_reappearance_restores_membership_and_rejects_old_delete(self):
        org = Organization()
        job = HarvestJobObj(source=HarvestSourceObj(owner_org=org['id']))
        body = dict(mock_ckan.DATASETS[0], state='active')
        first = HarvestObjectObj(job=job, guid=body['id'], content=json.dumps(body))
        harvester = CKANHarvester()
        assert harvester.import_stage(first) is True
        first.state = 'COMPLETE'
        first.save()
        membership = model.Session.query(model.Member).filter_by(
            group_id=org['id'], table_id=first.package_id, table_name='package',
            capacity='organization')
        deletion = HarvestObjectObj(job=job, guid=first.guid, package_id=first.package_id)
        assert harvester._delete_source_owned_package(deletion)
        assert membership.one().state == 'deleted'
        restored = HarvestObjectObj(job=job, guid=first.guid, content=first.content)
        assert harvester.import_stage(restored) is True
        assert membership.one().state == 'active'
        assert restored.package_id == first.package_id
        assert not harvester._delete_source_owned_package(deletion)
        assert 'superseded' in deletion.errors[0].message
        assert model.Package.get(first.package_id).state == 'active'
        assert restored.current

    def test_lookup_refreshes_owner_and_locks_until_rollback(self):
        owner, other = Organization(), Organization()
        dataset = Dataset(owner_org=owner['id'])
        obj = HarvestObjectObj(job__source__owner_org=owner['id'], guid='locked',
                               package_id=dataset['id'])
        obj.current = True
        obj.save()
        harvester = CKANHarvester()
        engine = model.Session.get_bind()
        params = dict(id=dataset['id'], owner=other['id'])
        cached = model.Package.get(dataset['id'])
        existing = harvester._find_existing_package({}, obj)
        harvester._prepare_package_write(obj, {}, existing)
        with engine.connect() as conn, pytest.raises(sa.exc.OperationalError) as error:
            conn.execute(sa.text('SELECT id FROM package WHERE id=:id FOR UPDATE NOWAIT'), params)
        assert error.value.orig.pgcode == '55P03'
        model.Session.rollback()
        assert cached.owner_org == owner['id']
        with engine.begin() as conn:
            conn.execute(sa.text('UPDATE package SET owner_org=:owner WHERE id=:id'), params)
        with pytest.raises(HarvestPackageOwnershipError, match='Cross-organization'):
            harvester._prepare_package_write(obj, {}, existing)

    def test_first_import_reserves_package_id_until_rollback(self):
        harvester = CKANHarvester()
        obj = HarvestObjectObj(guid='concurrent-id')
        harvester._assert_package_id_available(obj.guid, obj)
        attempt = sa.text(
            "SELECT pg_try_advisory_xact_lock(hashtext('ckanext.harvest.package'), hashtext(:id))")
        with model.Session.get_bind().connect() as conn:
            assert not conn.execute(attempt, {'id': obj.guid}).scalar()
            assert conn.execute(attempt, {'id': 'another-id'}).scalar()
            model.Session.rollback()
            assert conn.execute(attempt, {'id': obj.guid}).scalar()

    def test_rejected_import_rolls_back_remote_groups_and_orgs(self, monkeypatch):
        manual = Dataset()
        config = json.dumps({'remote_groups': 'create', 'remote_orgs': 'create'})
        group = {'id': str(uuid4()), 'name': 'remote-collection'}
        org = {'id': str(uuid4()), 'name': 'remote-owner'}
        body = dict(mock_ckan.DATASETS[0], id=manual['id'], groups=[group], owner_org=org['id'])
        obj = HarvestObjectObj(job__source__config=config, guid=manual['id'], content=json.dumps(body))
        harvester = CKANHarvester()
        monkeypatch.setattr(harvester, '_get_group', lambda *args: group.copy())
        monkeypatch.setattr(harvester, '_get_organization', lambda *args: org.copy())
        assert not harvester.import_stage(obj)
        assert 'collision denied' in obj.errors[0].message
        assert model.Group.get(group['id']) is None
        assert model.Group.get(org['id']) is None

    def test_import_rejects_ambiguous_same_source_history(self):
        org = Organization()
        source = HarvestSourceObj(owner_org=org['id'])
        job = HarvestJobObj(source=source)
        guid = mock_ckan.DATASETS[0]['id']
        first_package = Dataset(name='first-owned-package')
        second_package = Dataset(name='second-owned-package')
        HarvestObjectObj(
            guid=guid,
            package_id=first_package['id'],
            current=False,
            job=job)
        current_object = HarvestObjectObj(
            guid=guid,
            package_id=second_package['id'],
            job=job)
        # Το harvest_object_create δεν περνά το current· ορίζεται ρητά.
        current_object.current = True
        current_object.save()
        harvest_object = HarvestObjectObj(
            guid=guid,
            content=json.dumps(mock_ckan.DATASETS[0]),
            job=job)

        result = CKANHarvester().import_stage(harvest_object)

        assert result is None
        assert len(harvest_object.errors) == 1
        assert 'Ambiguous harvested package ownership denied' in (
            harvest_object.errors[0].message)

    def test_harvest(self):
        results_by_guid = run_harvest(
            url='http://localhost:%s/' % mock_ckan.PORT,
            harvester=CKANHarvester())

        result = results_by_guid['dataset1-id']
        assert result['state'] == 'COMPLETE'
        assert result['report_status'] == 'added'
        assert result['dataset']['name'] == mock_ckan.DATASETS[0]['name']
        assert result['errors'] == []

        result = results_by_guid[mock_ckan.DATASETS[1]['id']]
        assert result['state'] == 'COMPLETE'
        assert result['report_status'] == 'added'
        assert result['dataset']['name'] == mock_ckan.DATASETS[1]['name']
        assert result['errors'] == []
        assert was_last_job_considered_error_free()

    def test_harvest_twice(self):
        HarvestSourceObj(url='http://localhost:%s/' % mock_ckan.PORT,
                         source_type='ckan', owner_org=Organization()['id'])
        run_harvest(
            url='http://localhost:%s/' % mock_ckan.PORT,
            harvester=CKANHarvester())

        # change the modified date
        datasets = copy.deepcopy(mock_ckan.DATASETS)
        datasets[1]['metadata_modified'] = '2050-05-09T22:00:01.486366'
        with patch('ckanext.harvest.tests.harvesters.mock_ckan.DATASETS',
                   datasets):
            results_by_guid = run_harvest(
                url='http://localhost:%s/' % mock_ckan.PORT,
                harvester=CKANHarvester())

        # updated the dataset which has revisions
        result = results_by_guid[mock_ckan.DATASETS[1]['id']]
        assert result['state'] == 'COMPLETE'
        assert result['report_status'] == 'updated'
        assert result['dataset']['name'] == mock_ckan.DATASETS[1]['name']
        assert result['errors'] == []

        # the other dataset is unchanged and not harvested
        assert mock_ckan.DATASETS[0]['id'] not in result
        assert was_last_job_considered_error_free()

    def test_exclude_organizations(self):
        config = {'organizations_filter_exclude': ['org1']}
        results_by_guid = run_harvest(
            url='http://localhost:%s' % mock_ckan.PORT,
            harvester=CKANHarvester(),
            config=json.dumps(config))
        assert 'dataset1-id' not in results_by_guid
        assert mock_ckan.DATASETS[1]['id'] in results_by_guid

    def test_include_organizations(self):
        config = {'organizations_filter_include': ['org1']}
        results_by_guid = run_harvest(
            url='http://localhost:%s' % mock_ckan.PORT,
            harvester=CKANHarvester(),
            config=json.dumps(config))
        assert 'dataset1-id' in results_by_guid
        assert mock_ckan.DATASETS[1]['id'] not in results_by_guid

    def test_exclude_groups(self):
        config = {'groups_filter_exclude': ['group1']}
        results_by_guid = run_harvest(
            url='http://localhost:%s' % mock_ckan.PORT,
            harvester=CKANHarvester(),
            config=json.dumps(config))
        assert 'dataset1-id' not in results_by_guid
        assert mock_ckan.DATASETS[1]['id'] in results_by_guid

    def test_include_groups(self):
        config = {'groups_filter_include': ['group1']}
        results_by_guid = run_harvest(
            url='http://localhost:%s' % mock_ckan.PORT,
            harvester=CKANHarvester(),
            config=json.dumps(config))
        assert 'dataset1-id' in results_by_guid
        assert mock_ckan.DATASETS[1]['id'] not in results_by_guid

    def test_remote_groups_create(self):
        config = {'remote_groups': 'create'}
        results_by_guid = run_harvest(
            url='http://localhost:%s' % mock_ckan.PORT,
            harvester=CKANHarvester(),
            config=json.dumps(config))
        assert 'dataset1-id' in results_by_guid
        # Check that the remote group was created locally
        call_action('group_show', {}, id=mock_ckan.GROUPS[0]['id'])

    def test_harvest_info_in_package_show(self):
        results_by_guid = run_harvest(
            url='http://localhost:%s' % mock_ckan.PORT,
            harvester=CKANHarvester())
        assert 'dataset1-id' in results_by_guid

        # Check that the dataset extras has the harvest_object_id, harvest_source_id, and harvest_source_title
        dataset = call_action('package_show', {"for_view": True}, id=mock_ckan.DATASETS[0]['id'])
        extras_dict = dict((e['key'], e['value']) for e in dataset['extras'])
        assert 'harvest_object_id' in extras_dict
        assert 'harvest_source_id' in extras_dict
        assert 'harvest_source_title' in extras_dict

    def test_remote_groups_only_local(self):
        # Create an existing group
        Group(id='10037fa4-e683-4a67-892a-efba815e24ad', name='group1')

        config = {'remote_groups': 'only_local'}
        results_by_guid = run_harvest(
            url='http://localhost:%s' % mock_ckan.PORT,
            harvester=CKANHarvester(),
            config=json.dumps(config))
        assert 'dataset1-id' in results_by_guid

        # Check that the dataset was added to the existing local group
        dataset = call_action('package_show', {}, id=mock_ckan.DATASETS[0]['id'])
        assert dataset['groups'][0]['id'] == mock_ckan.DATASETS[0]['groups'][0]['id']

        # Check that the other remote group was not created locally
        with pytest.raises(toolkit.ObjectNotFound):
            call_action('group_show', {}, id='remote-group')

    def test_harvest_not_modified(self):
        HarvestSourceObj(url='http://localhost:%s/' % mock_ckan.PORT,
                         source_type='ckan', owner_org=Organization()['id'])
        run_harvest(
            url='http://localhost:%s/' % mock_ckan.PORT,
            harvester=CKANHarvester())

        results_by_guid = run_harvest(
            url='http://localhost:%s/' % mock_ckan.PORT,
            harvester=CKANHarvester())

        # The metadata_modified was the same for this dataset so the import
        # would have returned 'unchanged'
        result = results_by_guid[mock_ckan.DATASETS[1]['id']]
        assert result['state'] == 'COMPLETE'
        assert result['report_status'] == 'not modified'
        assert 'dataset' not in result
        assert result['errors'] == []
        assert was_last_job_considered_error_free()

    def test_harvest_whilst_datasets_added(self):
        results_by_guid = run_harvest(
            url='http://localhost:%s/datasets_added' % mock_ckan.PORT,
            harvester=CKANHarvester())

        assert sorted(results_by_guid.keys()) == [mock_ckan.DATASETS[1]['id'], mock_ckan.DATASETS[0]['id']]

    def test_harvest_site_down(self):
        results_by_guid = run_harvest(
            url='http://localhost:%s/site_down' % mock_ckan.PORT,
            harvester=CKANHarvester())
        assert not results_by_guid
        assert not was_last_job_considered_error_free()

    def test_default_tags(self):
        config = {'default_tags': [{'name': 'geo'}]}
        results_by_guid = run_harvest(
            url='http://localhost:%s' % mock_ckan.PORT,
            harvester=CKANHarvester(),
            config=json.dumps(config))
        tags = results_by_guid['dataset1-id']['dataset']['tags']
        tag_names = [tag['name'] for tag in tags]
        assert 'geo' in tag_names

    def test_default_tags_invalid(self):
        config = {'default_tags': ['geo']}  # should be list of dicts
        with pytest.raises(toolkit.ValidationError) as harvest_context:
            run_harvest(
                url='http://localhost:%s' % mock_ckan.PORT,
                harvester=CKANHarvester(),
                config=json.dumps(config))
        assert 'default_tags must be a list of dictionaries' in str(harvest_context.value)

    def test_default_groups(self):
        Group(name='group1')
        Group(name='group2')
        Group(name='group3')

        config = {'default_groups': ['group2', 'group3'],
                  'remote_groups': 'only_local'}
        tmp_c = toolkit.c
        try:
            # c.user is used by the validation (annoying),
            # however patch doesn't work because it's a weird
            # StackedObjectProxy, so we swap it manually
            toolkit.c = MagicMock(user='')
            results_by_guid = run_harvest(
                url='http://localhost:%s' % mock_ckan.PORT,
                harvester=CKANHarvester(),
                config=json.dumps(config))
        finally:
            toolkit.c = tmp_c
        assert results_by_guid['dataset1-id']['errors'] == []
        groups = results_by_guid['dataset1-id']['dataset']['groups']
        group_names = set(group['name'] for group in groups)
        # group1 comes from the harvested dataset
        # group2 & 3 come from the default_groups
        assert group_names, set(('group1', 'group2' == 'group3'))

    def test_default_groups_invalid(self):
        Group(name='group2')

        # should be list of strings
        config = {'default_groups': [{'name': 'group2'}]}
        with pytest.raises(toolkit.ValidationError) as harvest_context:
            run_harvest(
                url='http://localhost:%s' % mock_ckan.PORT,
                harvester=CKANHarvester(),
                config=json.dumps(config))
        assert 'default_groups must be a list of group names/ids' in str(harvest_context.value)

    def test_default_extras(self):
        config = {
            'default_extras': {
                'encoding': 'utf8',
                'harvest_url': '{harvest_source_url}/dataset/{dataset_id}'
            }
        }
        results_by_guid = run_harvest(
            url='http://localhost:%s' % mock_ckan.PORT,
            harvester=CKANHarvester(),
            config=json.dumps(config))
        assert results_by_guid['dataset1-id']['errors'] == []
        extras = results_by_guid['dataset1-id']['dataset']['extras']
        extras_dict = dict((e['key'], e['value']) for e in extras)
        assert extras_dict['encoding'] == 'utf8'
        assert extras_dict['harvest_url'] == 'http://localhost:8998/dataset/dataset1-id'

    def test_default_extras_invalid(self):
        config = {
            'default_extras': 'utf8',  # value should be a dict
        }
        with pytest.raises(toolkit.ValidationError) as harvest_context:
            run_harvest(
                url='http://localhost:%s' % mock_ckan.PORT,
                harvester=CKANHarvester(),
                config=json.dumps(config))
        assert 'default_extras must be a dictionary' in str(harvest_context.value)

    @patch('ckanext.harvest.harvesters.ckanharvester.CKANHarvester.config')
    @patch('ckanext.harvest.harvesters.ckanharvester.requests.get', side_effect=RequestException('Test.value'))
    def test_get_content_handles_request_exception(
        self, mock_requests_get, mock_config
    ):
        mock_config.return_value = {}

        harvester = CKANHarvester()

        with pytest.raises(ContentFetchError) as context:
            harvester._get_content("http://test.example.gov.uk")

        assert str(context.value) == 'Request error: Test.value'

    class MockHTTPError(HTTPError):
        def __init__(self):
            self.response = Mock()
            self.response.status_code = 404
            self.request = Mock()
            self.request.url = "http://test.example.gov.uk"

    @patch('ckanext.harvest.harvesters.ckanharvester.CKANHarvester.config')
    @patch('ckanext.harvest.harvesters.ckanharvester.requests.get', side_effect=MockHTTPError())
    def test_get_content_handles_http_error(
        self, mock_requests_get, mock_config
    ):
        mock_config.return_value = {}

        harvester = CKANHarvester()

        with pytest.raises(ContentFetchError) as context:
            harvester._get_content("http://test.example.gov.uk")

        assert str(context.value) == 'HTTP error: 404 http://test.example.gov.uk'
