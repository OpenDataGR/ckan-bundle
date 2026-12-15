import ckanext.harvest.logic.auth.update as _update


def harvest_source_patch(context, data_dict):
    # Κανονική συνάρτηση και όχι alias: το _get_logic_functions κρατά μόνο
    # συναρτήσεις που ορίζονται σε αυτό το module.
    return _update.harvest_source_update(context, data_dict)
