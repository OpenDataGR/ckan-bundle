import ckan.plugins.toolkit as toolkit
import ckan.model as model

from ckanext.showcase.model import ShowcaseAdmin

import logging
from ..utils import is_user_creator_of_showcase
from ..utils import is_showcase_approved
from ..utils import read_showcase
from . import moderation
from flask import g

log = logging.getLogger(__name__)


def get_auth_functions():
    return {
        'package_show': package_show,
        'ckanext_showcase_create': create,
        'ckanext_showcase_update': update,
        'ckanext_showcase_delete': delete,
        'ckanext_showcase_show': show,
        'ckanext_showcase_list': showcase_list,
        'ckanext_showcase_package_association_create': package_association_create,
        'ckanext_showcase_package_association_delete': package_association_delete,
        'ckanext_showcase_package_list': showcase_package_list,
        'ckanext_package_showcase_list': package_showcase_list,
        'ckanext_showcase_admin_add': add_showcase_admin,
        'ckanext_showcase_admin_remove': remove_showcase_admin,
        'ckanext_showcase_admin_list': showcase_admin_list,
        'ckanext_showcase_upload': showcase_upload,
    }


def _is_showcase_admin(context):
    '''
    Determines whether user in context can act as a showcase admin.
    '''
    user = context.get('user', '')
    userobj = model.User.get(user)
    if userobj == None:
        return False
    if getattr(userobj, 'sysadmin', False):
        return True
    return ShowcaseAdmin.is_user_showcase_admin(userobj)


def _get_logged_user_id(context):
    # The CKAN action context is authoritative and also works for API,
    # background and test calls that have no active Flask request context.
    if 'user' in context:
        userobj = model.User.get(context.get('user', ''))
    else:
        try:
            userobj = getattr(g, 'userobj', None)
        except RuntimeError:
            userobj = None

    return getattr(userobj, 'id', None)


def can_read_showcase(context, showcase_data_dict):
    """Return whether the current user may read a specific showcase.

    Approved showcases are public. A showcase that has not been approved may
    only be read by its creator, a Showcase Admin, or a sysadmin.
    """
    if is_showcase_approved(showcase_data_dict):
        return True

    if _is_showcase_admin(context):
        return True

    logged_user_id = _get_logged_user_id(context)
    if not logged_user_id:
        return False

    return is_user_creator_of_showcase(
        showcase_data_dict,
        logged_user_id,
    )


@toolkit.chained_auth_function
@toolkit.auth_allow_anonymous_access
def package_show(next_auth, context, data_dict):
    permission = next_auth(context, data_dict)
    if not permission['success']:
        return permission

    reference = data_dict.get('id') or data_dict.get('name_or_id')
    package = context.get('package')
    # Nested permission checks can inherit a package from a different action.
    if not isinstance(package, model.Package) or package.id != reference:
        package = model.Package.get(reference)
    if package is None:
        raise toolkit.ObjectNotFound(toolkit._('Dataset not found'))
    if package.type == 'showcase' and not can_read_showcase(context, moderation.approval_data(package)):
        return {'success': False, 'msg': toolkit._('You do not have access to this showcase')}
    return permission


def create(context, data_dict):
    """
    Custom auth function που θα επιτρέψει δημιουργία showcases αν υπάρχει συνδεδεμένος χρήστης
    """
    user = context.get('user')
    # Επιτρέπουμε όλους τους εγγεγραμμένους χρήστες
    if user:
        return {'success': True}

    # Αν είναι ο ιδιοκτήτης του συνόλου δεδομένων τοτε επέστρεψε true
    logged_user_id = _get_logged_user_id(context)
    if not logged_user_id:
        return {'success': False, 'msg': 'You must be logged in to create showcases'}
    is_logged_user_creator_of_showcase = is_user_creator_of_showcase(data_dict, logged_user_id)
    if is_logged_user_creator_of_showcase:
        return {'success': True}


    # Εμφανίζουμε σφάλμα όταν είναι ανώνυμος χρήστης
    return {'success': False, 'msg': 'You must be logged in to create showcases'}


def delete(context, data_dict):
    '''Delete a Showcase.

       Only sysadmin or users listed as Showcase Admins can delete a Showcase.
    '''
    return {'success': _is_showcase_admin(context)}


def can_update_showcase(context, stored, requested_status):
    if _is_showcase_admin(context):
        return True
    user_id = _get_logged_user_id(context)
    current = stored['approval_status']
    return bool(user_id and user_id == stored['creator_user_id']
                and current != 'approved'
                and requested_status in (None, current, 'pending'))


def update(context, data_dict):
    stored = moderation.stored_showcase(toolkit.get_or_bust(data_dict, 'id'))
    requested, _ = moderation.approval_fields(data_dict)
    return {'success': can_update_showcase(context, stored, requested)}


def _can_manage_package_association(context, showcase_id):
    if _is_showcase_admin(context):
        return True

    if not showcase_id:
        return False

    showcase_data_dict = read_showcase(showcase_id, context)
    approved = showcase_data_dict.get('approval_status') == 'approved'

    logged_user_id = _get_logged_user_id(context)
    if not logged_user_id:
        return False

    is_logged_user_creator_of_showcase = is_user_creator_of_showcase(
        showcase_data_dict,
        logged_user_id,
    )
    return is_logged_user_creator_of_showcase and not approved


@toolkit.auth_allow_anonymous_access
def show(context, data_dict):
    """Apply the approval-aware read policy to a showcase."""
    showcase_data_dict = data_dict.get('_showcase_for_auth')
    if not isinstance(showcase_data_dict, dict):
        return {
            'success': False,
            'msg': 'Showcase data is required for authorization',
        }

    return {
        'success': can_read_showcase(context, showcase_data_dict),
        'msg': 'You do not have access to this showcase',
    }


@toolkit.auth_allow_anonymous_access
def showcase_list(context, data_dict):
    '''All users can access a showcase list'''
    return {'success': True}


def package_association_create(context, data_dict):
    '''Create a package showcase association.

       Μόνο αν ο συνδεδεμένος χρήστης είναι
       1. Διαχειριστές συστήματος
       2. Διαχειριστές εφαρμογών μπορούν να κάνουν update ένα showcase
       3. Δημιουργός της εφαρμογής
    '''

    showcase_id = data_dict.get('showcase_id')
    return {'success': _can_manage_package_association(context, showcase_id)}


def package_association_delete(context, data_dict):
    '''Delete a package showcase association.

       Showcase admins μπορούν πάντα να αφαιρούν association.
       Ο creator μπορεί μόνο όσο το showcase δεν είναι approved.
    '''
    showcase_id = data_dict.get('showcase_id')
    return {'success': _can_manage_package_association(context, showcase_id)}


@toolkit.auth_allow_anonymous_access
def showcase_package_list(context, data_dict):
    '''All users can access a showcase's package list'''
    return {'success': True}


@toolkit.auth_allow_anonymous_access
def package_showcase_list(context, data_dict):
    '''All users can access a packages's showcase list'''
    return {'success': True}


def add_showcase_admin(context, data_dict):
    '''Only sysadmins can add users to showcase admin list.'''
    return {'success': False}


def remove_showcase_admin(context, data_dict):
    '''Only sysadmins can remove users from showcase admin list.'''
    return {'success': False}


def showcase_admin_list(context, data_dict):
    '''Only sysadmins can list showcase admin users.'''
    return {'success': False}


def showcase_upload(context, data_dict):
    '''Only sysadmins can upload images.'''
    return {'success': _is_showcase_admin(context)}
