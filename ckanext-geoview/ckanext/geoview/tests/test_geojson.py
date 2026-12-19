from unittest.mock import Mock

import pytest

from ckan.tests import factories
from ckan.plugins import toolkit

from ckanext.geoview.plugin import GeoJSONView

@pytest.mark.ckan_config('ckan.views.default_views', 'geojson_view')
def test_geojson_view_is_rendered(app):
    view_default_title = GeoJSONView().info()["title"]
    dataset = factories.Dataset()

    for format in GeoJSONView.GeoJSON:
        resource = factories.Resource(
            name='My Resource',
            format=format,
            package_id=dataset['id']
        )

        if toolkit.check_ckan_version("2.9"):
            url = toolkit.url_for(
                "{}_resource.read".format(dataset["type"]),
                id=dataset["name"],
                resource_id=resource["id"],
            )
        else:
            url = toolkit.url_for(
                controller="package",
                action="resource_read",
                id=resource["package_id"],
                resource_id=resource["id"],
            )
        
        res = app.get(url)
        assert 'class="resource-view"' in res.body
        assert 'data-title="{}"'.format(view_default_title) in res.body
        assert 'id="view-' in res.body


@pytest.mark.usefixtures("with_plugins", "clean_db")
@pytest.mark.ckan_config("ckan.plugins", "geojson_view")
@pytest.mark.parametrize("signed_in", [False, True], ids=["anonymous", "non_member"])
def test_private_cache_access_denied_before_sas_signing(app, monkeypatch, signed_in):
    """N1: a caller denied by CKAN must not receive a signed cache redirect."""
    from ckanext.azurefilestore import uploader

    username = factories.User()["name"] if signed_in else None
    resource_id = "private-resource-fixture"
    resource_show = Mock(side_effect=toolkit.NotAuthorized())
    get_action = toolkit.get_action

    def lookup_action(name):
        return resource_show if name == "resource_show" else get_action(name)

    monkeypatch.setattr(toolkit, "get_action", lookup_action)
    azure = Mock()
    signer = azure.return_value.generate_sas_url
    signer.return_value = "https://storage.invalid/test-only"
    monkeypatch.setattr(uploader, "BaseAzureUploader", azure)

    url = toolkit.url_for("geojson_view.geoview_sas_redirect",
                          resource_id=resource_id, filename="preview.geojson")
    response = app.get(url, extra_environ={"REMOTE_USER": username} if signed_in else {},
                       follow_redirects=False)

    assert response.status_code == 403
    assert "Location" not in response.headers
    signer.assert_not_called()
    resource_show.assert_called_once()
    context, data = resource_show.call_args.args
    assert (context.get("user") or None) == username
    assert not context.get("ignore_auth")
    assert data["id"] == resource_id


@pytest.mark.usefixtures("with_plugins", "clean_db")
@pytest.mark.ckan_config("ckan.plugins", "geojson_view")
class TestSasRedirect:
    def test_missing_resource_returns_404(self, app, monkeypatch):
        from ckanext.azurefilestore import uploader

        azure = Mock()
        monkeypatch.setattr(uploader, "BaseAzureUploader", azure)
        url = toolkit.url_for("geojson_view.geoview_sas_redirect",
                              resource_id="missing-resource", filename="preview.geojson")
        response = app.get(url, follow_redirects=False)

        assert response.status_code == 404
        assert "Location" not in response.headers
        azure.assert_not_called()

    @pytest.mark.parametrize("private", [False, True], ids=["public_anonymous", "private_member"])
    def test_readable_resource_redirects(self, app, monkeypatch, private):
        from ckanext.azurefilestore import uploader

        environ = {}
        users = []
        if private:
            member = factories.User()
            users = [{"name": member["name"], "capacity": "member"}]
            environ["REMOTE_USER"] = member["name"]
        org = factories.Organization(users=users)
        dataset = factories.Dataset(owner_org=org["id"], private=private)
        resource = factories.Resource(package_id=dataset["id"])

        azure = Mock()
        signer = azure.return_value.generate_sas_url
        signer.return_value = "https://storage.invalid/test-only"
        monkeypatch.setattr(uploader, "BaseAzureUploader", azure)
        url = toolkit.url_for("geojson_view.geoview_sas_redirect",
                              resource_id=resource["id"], filename="preview.geojson")
        response = app.get(url, extra_environ=environ, follow_redirects=False)

        assert response.status_code == 302
        assert response.headers["Location"] == signer.return_value
        signer.assert_called_once()
