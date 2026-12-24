from ckanext.data_gov_gr.plugin import DataGovGrPlugin


def test_before_resource_create_sets_default_for_missing_size():
    plugin = DataGovGrPlugin()
    for resource in [
        {"url": "https://example.test/data.csv"},
        {"url": "https://example.test/data.json", "size": ""},
        {"url": "https://example.test/data.xml", "size": None},
    ]:
        plugin.before_resource_create({}, resource)

        assert resource["size"] == 1


def test_before_resource_create_preserves_positive_size():
    plugin = DataGovGrPlugin()
    for size in (2048, "4096"):
        resource = {"url": "https://example.test/data.csv", "size": size}

        plugin.before_resource_create({}, resource)

        assert resource["size"] == size


def test_before_resource_create_normalizes_invalid_size():
    plugin = DataGovGrPlugin()
    for size in (0, "unknown", -1):
        resource = {"url": "https://example.test/data.csv", "size": size}

        plugin.before_resource_create({}, resource)

        assert resource["size"] == 1


def test_before_resource_create_skips_upload_size_default():
    plugin = DataGovGrPlugin()
    for resource in [
        {"url": "file.csv", "upload": object()},
        {"url": "", "url_type": "upload"},
    ]:
        plugin.before_resource_create({}, resource)

        assert "size" not in resource


def test_before_resource_create_defaults_tabledesigner_size():
    plugin = DataGovGrPlugin()
    for resource in [
        {"url": "", "url_type": "tabledesigner"},
        {"url": "", "resource_type": "tabledesigner"},
    ]:
        plugin.before_resource_create({}, resource)

        assert resource["size"] == 1


def test_before_resource_update_preserves_existing_size_when_omitted():
    resource = {"url": "https://example.test/updated.csv"}

    DataGovGrPlugin().before_resource_update({}, {"size": 2048}, resource)

    assert resource["size"] == 2048


def test_before_resource_update_defaults_size_when_missing_from_both():
    resource = {"url": "https://example.test/updated.csv"}

    DataGovGrPlugin().before_resource_update({}, {}, resource)

    assert resource["size"] == 1
