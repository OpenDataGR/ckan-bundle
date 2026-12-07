"""Approval state shared by Showcase actions and CKAN package validation."""
import ckan.model as model
import ckan.plugins.toolkit as tk


def stored_showcase(reference, *, lock=False):
    package = model.Package.get(reference, for_update=lock)
    if package is None or package.type != 'showcase':
        raise tk.ObjectNotFound(tk._('Showcase not found'))
    return approval_data(package)


def approval_data(package):
    # Query the active extra directly. Both reads and locked updates need the
    # stored decision even when a previous call has populated the ORM extras.
    status = model.Session.query(model.PackageExtra.value).filter_by(
        package_id=package.id, key='approval_status', state='active'
    ).scalar()
    return {
        'id': package.id,
        'type': package.type,
        'creator_user_id': package.creator_user_id,
        'approval_status': status or 'pending',
    }


def approval_fields(data):
    """Return one status and the other extras, rejecting ambiguous inputs."""
    statuses = [data['approval_status']] if 'approval_status' in data else []
    other_extras = []
    extras = data.get('extras', [])
    if not isinstance(extras, list) or not all(isinstance(item, dict) for item in extras):
        raise tk.ValidationError({'extras': [tk._('Expected a list of extras')]})
    for extra in extras:
        if extra.get('key') != 'approval_status':
            other_extras.append(extra)
            continue
        if extra.get('deleted'):
            raise tk.ValidationError({'approval_status': [tk._('Approval status is required')]})
        statuses.append(extra.get('value'))

    if not statuses:
        return None, other_extras
    if any(value not in ('pending', 'approved', 'rejected') for value in statuses):
        raise tk.ValidationError({'approval_status': [tk._('Invalid approval status')]})
    if any(value != statuses[0] for value in statuses):
        raise tk.ValidationError({'approval_status': [tk._('Conflicting approval statuses')]})
    return statuses[0], other_extras
