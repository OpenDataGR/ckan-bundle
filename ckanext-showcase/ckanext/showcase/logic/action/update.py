import ckan.lib.uploader as uploader
import ckan.plugins.toolkit as toolkit
from ckanext.showcase.logic import auth, moderation
from ckanext.showcase.logic.notifications import (
    send_showcase_status_change_notifications,
)


def _build_updated_showcase_for_notifications(context, existing_pkg, data_dict, pkg):
    showcase_id = None
    if isinstance(pkg, dict):
        showcase_id = pkg.get('id')
    else:
        showcase_id = pkg or data_dict.get('id')

    if showcase_id:
        try:
            updated_showcase = toolkit.get_action('ckanext_showcase_show')(
                context,
                {'id': showcase_id},
            )
            if data_dict.get('approval_status') and not updated_showcase.get('approval_status'):
                updated_showcase['approval_status'] = data_dict.get('approval_status')
            return updated_showcase
        except Exception:
            pass

    updated_showcase = dict(existing_pkg or {})
    updated_showcase.update(data_dict or {})

    if not updated_showcase.get('id'):
        updated_showcase['id'] = showcase_id

    return updated_showcase


def showcase_update(context, data_dict):
    # CKAN's action wrapper shares an audit stack with check_access. A shallow
    # copy preserves that stack without changing the caller's authorization.
    check_context = dict(context, ignore_auth=False)
    toolkit.check_access('ckanext_showcase_update', check_context, data_dict)
    actor = toolkit.fresh_context(check_context)

    stored = moderation.stored_showcase(toolkit.get_or_bust(data_dict, 'id'), lock=True)
    data_dict = dict(data_dict)
    requested, extras = moderation.approval_fields(data_dict)
    if 'extras' in data_dict:
        data_dict['extras'] = extras
    if requested is None:
        requested = stored['approval_status'] if auth._is_showcase_admin(actor) else 'pending'
    # The state may have changed since the initial permission check.
    if not auth.can_update_showcase(actor, stored, requested):
        raise toolkit.NotAuthorized(toolkit._('Not authorized to edit this Showcase'))
    data_dict['approval_status'] = requested

    existing_pkg = toolkit.get_action('ckanext_showcase_show')(
        toolkit.fresh_context(actor), {'id': stored['id']})
    old_image_url = existing_pkg.get('image_url') or ''
    old_filename = old_image_url if old_image_url and not old_image_url.startswith('http') else None
    upload = uploader.get_uploader('showcase', old_filename)
    upload.update_data_dict(data_dict, 'image_url', 'image_upload', 'clear_upload')
    upload.upload(uploader.get_max_image_size())

    write_context = toolkit.fresh_context(actor)
    write_context['ignore_auth'] = True
    if 'return_id_only' in context:
        write_context['return_id_only'] = context['return_id_only']
    pkg = toolkit.get_action('package_update')(write_context, data_dict)
    updated_showcase = _build_updated_showcase_for_notifications(
        toolkit.fresh_context(actor), existing_pkg, data_dict, pkg,
    )

    try:
        send_showcase_status_change_notifications(
            actor,
            existing_pkg,
            updated_showcase,
        )
    except Exception as e:
        toolkit.error_shout(f"Email sending failed: {e}")

    return pkg
