import pytest

from ckan import model
from ckan.tests import factories
from ckanext.report.report_registry import ReportRegistry


pytestmark = [
    pytest.mark.ckan_config("ckan.plugins", "orgreport report scheming_organizations"),
    pytest.mark.ckan_config(
        "scheming.organization_schemas",
        "ckanext.data_gov_gr.schemas:publisher_organization.yaml",
    ),
    pytest.mark.usefixtures("with_plugins", "clean_db", "clean_index"),
]


def test_email_report_is_restricted_to_sysadmins():
    report = ReportRegistry().get_report("org-email-status")
    assert not report.authorize(None, {})
    assert not report.authorize(model.User(sysadmin=False), {})
    assert report.authorize(model.User(sysadmin=True), {})


def test_email_report_counts_and_lists_missing_addresses_first():
    present = factories.Organization(title="Alpha", email="info@example.org")
    missing = factories.Organization(title="Beta")
    report = ReportRegistry().get_report("org-email-status")
    result = report.generate()

    assert result["total"] == 2
    assert result["with_email"] == result["without_email"] == 1
    assert [(row["name"], row["email"]) for row in result["table"]] == [
        (missing["name"], ""),
        (present["name"], "info@example.org"),
    ]
    assert report.generate(organization=present["name"])["table"] == result["table"][1:]
