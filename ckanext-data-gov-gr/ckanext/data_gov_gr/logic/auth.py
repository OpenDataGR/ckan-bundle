from __future__ import annotations

from typing import Any, Dict

import ckan.authz as authz
import ckan.model as model

import ckan.plugins.toolkit as toolkit
from ckanext.keycloak.helpers import enable_internal_login

from ckanext.data_gov_gr import roles


HARVEST_SOURCE_MANAGEMENT_MODE_CONFIG = (
    "ckanext.data_gov_gr.harvest_sources.management_mode"
)
HARVEST_SOURCE_MANAGEMENT_MODE_SYSADMIN_ONLY = "sysadmin_only"
_CKAN_DEFAULT = "ckan_default"
_HARVEST_JOB_READ_FLAG = "_data_gov_gr_harvest_job_read"


def _management_mode(context):
    if context.get(_HARVEST_JOB_READ_FLAG) or context.get("ignore_auth"):
        return _CKAN_DEFAULT
    mode = toolkit.config.get(
        HARVEST_SOURCE_MANAGEMENT_MODE_CONFIG,
        HARVEST_SOURCE_MANAGEMENT_MODE_SYSADMIN_ONLY,
    )
    return str(mode).strip().lower()


def _management_denial(context, mode):
    """Επιστρέφει τοπική άρνηση ή None, οπότε ισχύει το αποτέλεσμα του CKAN."""
    if mode == _CKAN_DEFAULT:
        return None
    if mode == HARVEST_SOURCE_MANAGEMENT_MODE_SYSADMIN_ONLY:
        if authz.is_sysadmin(context.get("user")):
            return None
        message = toolkit._("Only sysadmins can create or manage harvest sources.")
    else:
        message = toolkit._(
            "Harvest source management is disabled because its authorization "
            "mode is invalid."
        )
    return {"success": False, "msg": message}


def _manage_source(next_auth, context, data_dict):
    denial = _management_denial(context, _management_mode(context))
    return denial or next_auth(context, data_dict)


def _create_package(next_auth, context, data_dict):
    # Το CKAN ελέγχει την πρόσβαση στη φόρμα νέας πηγής πριν αυτή δώσει τύπο.
    package_type = data_dict.get("type")
    if package_type == "harvest" or (
        not package_type and toolkit.get_endpoint() == ("harvest", "new")
    ):
        return _manage_source(next_auth, context, data_dict)
    return next_auth(context, data_dict)


def _change_package(next_auth, context, data_dict):
    mode = _management_mode(context)
    if mode == _CKAN_DEFAULT:
        return next_auth(context, data_dict)

    # Ελέγχεται και η μετατροπή τύπου, όχι μόνο ο αποθηκευμένος τύπος. Το
    # context["package"] μπορεί να το έβαλε προηγούμενη action, γι' αυτό
    # προηγείται το id του αιτήματος.
    if data_dict.get("type") != "harvest":
        package_id = data_dict.get("id")
        package = model.Package.get(package_id) if package_id else context.get("package")
        if getattr(package, "type", None) != "harvest":
            return next_auth(context, data_dict)
    return _management_denial(context, mode) or next_auth(context, data_dict)


def _read_job(next_auth, context, data_dict):
    # Το harvest ελέγχει την ανάγνωση jobs μέσω harvest_source_update και
    # package_update. Η σημαία μένει μόνο στους εσωτερικούς ελέγχους.
    return next_auth({**context, _HARVEST_JOB_READ_FLAG: True}, data_dict)


def _bulk_change(next_auth, context, data_dict):
    # Τα bulk_update_* του CKAN δεν περνούν από package_update. Πρώτα ο
    # έλεγχος του οργανισμού.
    result = next_auth(context, data_dict)
    ids = data_dict.get("datasets")
    if not result.get("success") or not ids:
        return result
    mode = _management_mode(context)
    if mode == _CKAN_DEFAULT:
        return result
    source = model.Session.query(model.Package.id).filter(
        model.Package.id.in_(ids),
        model.Package.owner_org == data_dict.get("org_id"),
        model.Package.type == "harvest",
    ).first()
    if source is None:
        return result
    return _management_denial(context, mode) or result


def _auth_chain(name, policy):
    @toolkit.chained_auth_function
    def check(next_auth, context, data_dict):
        return policy(next_auth, context, data_dict or {})

    # Το CKAN βάζει το όνομα της συνάρτησης στο μήνυμα για ανώνυμους.
    check.__name__ = name
    if name in ("package_create", "package_update"):
        return toolkit.auth_allow_anonymous_access(check)
    return check


def harvest_auth_functions(harvest_enabled: bool):
    policies = {
        "package_create": _create_package,
        "package_update": _change_package,
        "package_patch": _change_package,
        "package_delete": _change_package,
        "bulk_update_delete": _bulk_change,
        "bulk_update_private": _bulk_change,
        "bulk_update_public": _bulk_change,
    }
    # Το CKAN κάνει chain μόνο σε auth functions φορτωμένου plugin.
    if harvest_enabled:
        policies.update({
            "harvest_source_create": _manage_source,
            "harvest_source_update": _manage_source,
            "harvest_source_patch": _manage_source,
            "harvest_source_delete": _manage_source,
            "harvest_source_clear": _manage_source,
            "harvest_source_reindex": _manage_source,
            "harvest_job_create": _manage_source,
            "harvest_send_job_to_gather_queue": _manage_source,
            "harvest_job_abort": _manage_source,
            "harvest_job_show": _read_job,
            "harvest_job_list": _read_job,
        })
    return {name: _auth_chain(name, policy) for name, policy in policies.items()}


def _dataset_activity_stream_visibility_is_restricted() -> bool:
    return toolkit.asbool(
        toolkit.config.get(
            "ckanext.data_gov_gr.activity_stream.dataset.restrict_visibility",
            True,
        )
    )


def _user_can_view_dataset_activity_stream(
    context: Dict[str, Any], package_id_or_name: str | None
) -> bool:
    user_name = context.get("user")

    if authz.is_sysadmin(user_name):
        return True

    if not package_id_or_name:
        return False

    if not user_name:
        return False

    package = model.Package.get(package_id_or_name)
    if not package or not package.owner_org:
        return False

    user_role = authz.users_role_for_group_or_org(package.owner_org, user_name)
    return roles.is_admin_capacity(user_role)


def _user_can_view_organization_activity_stream(
    context: Dict[str, Any], organization_id_or_name: str | None
) -> bool:
    user_name = context.get("user")

    if authz.is_sysadmin(user_name):
        return True

    if not organization_id_or_name:
        return False

    if not user_name:
        return False

    organization = model.Group.get(organization_id_or_name)
    if not organization or not organization.is_organization:
        return False

    user_role = authz.users_role_for_group_or_org(organization.id, user_name)
    return roles.is_admin_capacity(user_role)


def organization_list_with_user_extras_auth(context, data_dict):
    """
    Authorization function for organization_list_with_user_extras.
    Only sysadmins are allowed to access this action.
    """
    # Check if user is a sysadmin
    return {'success': toolkit.check_access('sysadmin', context, data_dict)}

def user_organization_capacity_auth(context, data_dict):
    """
    Authorization function for user_organization_capacity.
    Only sysadmins are allowed to access this action.
    """
    # Check if user is a sysadmin
    return {'success': toolkit.check_access('sysadmin', context, data_dict)}

def check_user_org_permission(context: Dict[str, Any], data_dict: Dict[str, Any]) -> Dict[str, bool]:
    """
    Auth function για το check_user_org_permission endpoint.
    Επιτρέπει ανώνυμη πρόσβαση καθώς ο έλεγχος εξουσιοδότησης γίνεται εσωτερικά.
    """
    return {'success': True}

def user_reset_override(context, data_dict):
    """Override της user_reset function που ελέγχει αν είναι ενεργοποιημένο το internal login"""
    if not enable_internal_login():
        return {'success': False, 'msg': 'Password reset is disabled when internal login is not enabled'}
    else:
        return {'success': True}


@toolkit.chained_auth_function
@toolkit.auth_allow_anonymous_access
def package_activity_list(next_auth, context, data_dict):
    auth_result = next_auth(context, data_dict)

    if not auth_result.get("success"):
        return auth_result

    if not _dataset_activity_stream_visibility_is_restricted():
        return auth_result

    if _user_can_view_dataset_activity_stream(context, data_dict.get("id")):
        return auth_result

    return {
        "success": False,
        "msg": toolkit._(
            "The dataset activity stream is restricted to authorized users."
        ),
    }


@toolkit.chained_auth_function
@toolkit.auth_allow_anonymous_access
def organization_activity_list(next_auth, context, data_dict):
    auth_result = next_auth(context, data_dict)

    if not auth_result.get("success"):
        return auth_result

    if _user_can_view_organization_activity_stream(context, data_dict.get("id")):
        return auth_result

    return {
        "success": False,
        "msg": toolkit._(
            "The organization activity stream is restricted to organization "
            "admins and sysadmins."
        ),
    }
