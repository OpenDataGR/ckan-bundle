from ckanext.showcase.logic import notifications


def test_notification_subject_uses_site_title(monkeypatch):
    monkeypatch.setattr(
        notifications.toolkit,
        'config',
        {'ckan.site_title': 'Data.gov.gr'},
    )

    assert (
        notifications._format_notification_subject('Subject')
        == 'Data.gov.gr: Subject'
    )


def test_notification_subject_without_site_title_has_no_prefix(monkeypatch):
    monkeypatch.setattr(notifications.toolkit, 'config', {})

    assert notifications._format_notification_subject('Subject') == 'Subject'


def test_notification_subject_with_blank_site_title_has_no_prefix(monkeypatch):
    monkeypatch.setattr(
        notifications.toolkit,
        'config',
        {'ckan.site_title': '   '},
    )

    assert notifications._format_notification_subject('Subject') == 'Subject'
