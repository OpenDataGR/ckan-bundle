# encoding: utf-8

try:
    from unittest import mock
except ImportError:
    import mock
import pytest
from lxml import html
from collections import OrderedDict
import datetime

from ckan.plugins import toolkit
from ckan.tests import factories, helpers

from ckanext.pages.db import Page
from ckanext.pages.logic import schema

ckan_29_or_higher = toolkit.check_ckan_version(u'2.9')


@pytest.mark.usefixtures("with_plugins", "clean_db")
@pytest.mark.ckan_config("ckan.plugins", "pages")
class TestPages():

    def test_create_page(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        page = 'test_page'
        response = app.post(
            url=toolkit.url_for('pages_edit', page=page),
            params={
                'title': 'Page Title',
                'name': 'page_name',
                'private': False,
            },
            extra_environ=env,
        )
        assert '<h1 class="page-heading">Page Title</h1>' in response.body

    @pytest.mark.ckan_config('ckanext.pages.allow_html', 'True')
    def test_rendering_with_html_allowed(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        page = 'test_html_page'
        response = app.post(
            url=toolkit.url_for('pages_edit', page=page),
            params={
                'title': 'Allowed',
                'name': 'page_html_allowed',
                'content': '<a href="/test">Test Link</a>',
                'private': False,
            },
            extra_environ=env,
        )
        assert '<h1 class="page-heading">Allowed</h1>' in response.body
        assert 'Test Link' in response.body

    @pytest.mark.ckan_config('ckanext.pages.allow_html', False)
    def test_rendering_with_html_disallowed(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        page = 'test_html_page'
        response = app.post(
            url=toolkit.url_for('pages_edit', page=page),
            params={
                'title': 'Disallowed',
                'name': 'page_html_disallowed',
                'content': '<a href="/test">Test Link</a>',
                'private': False,
            },
            extra_environ=env,
        )
        assert '<h1 class="page-heading">Disallowed</h1>' in response.body
        assert 'Test Link' in response.body
        assert '<a href="/test">Test Link</a>' not in response.body

    @pytest.mark.ckan_config('ckanext.pages.allow_html', False)
    def test_rendering_no_p_tags_added_with_html_disallowed(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        page = 'test_html_page_p'
        response = app.post(
            url=toolkit.url_for('pages_edit', page=page),
            params={
                'title': 'Disallowed',
                'name': 'page_html_disallowed_p',
                'content': 'Hi there **you**',
                'private': False,
            },
            extra_environ=env,
        )
        assert '<p>Hi there <strong>you</strong></p>' in response.body

    @pytest.mark.ckan_config('ckanext.pages.allow_html', True)
    def test_rendering_no_div_tags_added_with_html_allowed(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        page = 'test_html_page_div'
        response = app.post(
            url=toolkit.url_for('pages_edit', page=page),
            params={
                'title': 'Disallowed',
                'name': 'page_html_allowed_div',
                'content': '<p>Hi there</p>',
                'private': False,
            },
            extra_environ=env,
        )
        assert '<p>Hi there</p>' in response.body
        assert '<div><p>Hi there</p></div>' not in response.body

    def test_pages_index(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        url = toolkit.url_for('pages.pages_index')
        response = app.get(url, status=200, extra_environ=env)
        assert '<h1 class="page-heading page-list-header">Pages</h1>' in response.body
        assert 'Add page</a>' in response.body

    def test_blog_index(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        endpoint = 'pages.blog_index'
        url = toolkit.url_for(endpoint)
        response = app.get(url, status=200, extra_environ=env)
        assert '<h1 class="page-heading page-list-header">Blog</h1>' in response.body
        assert 'Add Article</a>' in response.body

    def test_blog_sidebar_links_do_not_include_double_slashes(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}

        helpers.call_action(
            "ckanext_pages_update",
            {"user": user["name"]},
            name="current-blog-post",
            title="Current Blog Post",
            content="This is the current blog post",
            page_type="blog",
            publish_date="2024-10-15",
            private=False,
        )
        helpers.call_action(
            "ckanext_pages_update",
            {"user": user["name"]},
            name="linked-blog-post",
            title="Linked Blog Post",
            content="This is the linked blog post",
            page_type="blog",
            publish_date="2024-10-16",
            private=False,
        )

        response = app.get(
            toolkit.url_for('pages.blog_show', page="current-blog-post"),
            status=200,
            extra_environ=env,
        )

        assert 'href="/blog/linked-blog-post"' in response.body
        assert 'href="/blog//linked-blog-post"' not in response.body

    @pytest.mark.ckan_config('ckan.root_path', '/data/')
    def test_pages_nav_main_handles_trailing_root_path(self):
        from ckanext.pages import plugin

        pages = [{
            'page_type': 'blog',
            'name': 'welcome',
            'title': 'Welcome',
        }]

        with mock.patch.object(plugin, 'core_build_nav_main',
                               return_value=plugin.tk.literal('')):
            with mock.patch.object(plugin.tk, 'get_action',
                                   return_value=lambda context, data_dict: pages):
                with mock.patch.object(plugin.tk, 'get_endpoint',
                                       return_value=('home', 'index')):
                    output = plugin.build_pages_nav_main()

        assert 'href="/data/blog/welcome"' in str(output)
        assert 'href="/data//blog/welcome"' not in str(output)

    def test_organization_pages_index(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        org = factories.Organization()

        endpoint = 'pages.organization_pages_index'
        url = toolkit.url_for(endpoint, id=org['id'])
        response = app.get(url, status=200, extra_environ=env)
        assert '<h1 class="page-heading page-list-header">Pages</h1>' in response.body
        assert 'Add page</a>' in response.body

    @pytest.mark.ckan_config('ckanext.pages.organization', True)
    @pytest.mark.ckan_config('ckanext.pages.editor', 'ckeditor')
    def test_organization_ckeditor_isolates_new_and_existing_pages(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        org = factories.Organization()
        new_url = toolkit.url_for('pages.organization_pages_new', id=org['name'])
        response = app.get(new_url, status=200, extra_environ=env)
        field = html.fromstring(response.body).get_element_by_id('field-content-ck')
        assert field.get('data-module-isolate') == 'true'

        content = '<style>body {max-width: 980px;}</style><p>MeteoKav</p>'
        params = {'name': 'weather', 'content': content + '<script src="/chart.js"></script>', 'private': False}
        response = app.post(new_url, params=dict(params, title=''), extra_environ=env)
        assert html.fromstring(response.body).get_element_by_id('field-content-ck').value.strip() == content
        app.post(new_url, params=dict(params, title='Weather'), extra_environ=env)
        assert Page.get(group_id=org['id'], name='weather').content == content
        edit_url = toolkit.url_for('pages.organization_pages_edit', id=org['name'], page='weather')
        response = app.get(edit_url, status=200, extra_environ=env)
        field = html.fromstring(response.body).get_element_by_id('field-content-ck')
        assert field.get('data-module-isolate') == 'true'
        assert field.value.strip() == content
        assert '<style>body {max-width: 980px;}</style>' not in response.body

    @pytest.mark.ckan_config('ckanext.pages.group', True)
    @pytest.mark.ckan_config('ckanext.pages.editor', 'ckeditor')
    def test_other_page_forms_keep_default_ckeditor(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        group = factories.Group()
        for url in (toolkit.url_for('pages.new'), toolkit.url_for('pages.blog_new'),
                    toolkit.url_for('pages.group_pages_new', id=group['name'])):
            response = app.get(url, status=200, extra_environ=env)
            field = html.fromstring(response.body).get_element_by_id('field-content-ck')
            assert field.get('data-module') == 'ckedit'
            assert 'data-module-isolate' not in field.attrib

    @pytest.mark.ckan_config('ckanext.pages.organization', True)
    @pytest.mark.ckan_config('ckanext.pages.editor', 'ckeditor')
    def test_organization_styles_are_scoped_only_on_display(self, app):
        user = factories.Sysadmin()
        org = factories.Organization()
        content = (
            '<script type="application/json" id="chart-data">[1,2]</script>'
            '<style>body {max-width: 980px;} td {padding: 1em;}</style>'
            '<table><tr><td>Quality flags</td></tr></table>'
        )
        helpers.call_action(
            'ckanext_org_pages_update', {'user': user['name']},
            org_id=org['id'], name='weather', title='Weather',
            content=content, private=False,
        )

        url = toolkit.url_for('pages.organization_pages_show',
                              id=org['name'], page='weather')
        response = app.get(url, status=200)
        assert 'chart-data' not in response.body
        assert '@scope (.ckanext-pages-org-article)' in response.body
        assert ':scope {max-width: 980px;}' in response.body
        assert '<td>Quality flags</td>' in response.body
        assert 'body {max-width: 980px;}' not in response.body
        saved = helpers.call_action(
            'ckanext_pages_show', {'user': user['name']},
            org_id=org['id'], page='weather',
        )
        assert '<script' not in saved['content']
        assert 'body {max-width: 980px;}' in saved['content']
        assert '@scope' not in saved['content']
        assert next(iter(saved['revisions'].values()))['content'] == saved['content']

    @pytest.mark.ckan_config('ckanext.pages.organization', True)
    @pytest.mark.ckan_config('ckanext.pages.editor', 'ckeditor')
    def test_existing_organization_html_is_clean_on_read_without_rewriting(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        org = factories.Organization()
        source = '<style>body {color: navy}</style><p onclick="handler()">Weather</p><script src="/chart.js"></script>'
        page = Page(group_id=org['id'], name='legacy', title='Legacy', content=source, private=False, revisions={})
        page.save()
        kwargs = dict(id=org['name'], page='legacy')
        response = app.get(toolkit.url_for('pages.organization_pages_show', **kwargs), status=200)
        article = html.fromstring(response.body).find('.//div[@class="ckanext-pages-org-article"]')
        assert article.find('script') is None
        assert article.find('p').attrib == {}
        assert ':scope {color: navy}' in article.find('style').text
        url = toolkit.url_for('pages.organization_pages_edit', **kwargs)
        response = app.get(url, status=200, extra_environ=env)
        value = html.fromstring(response.body).get_element_by_id('field-content-ck').value.strip()
        assert value == '<style>body {color: navy}</style><p>Weather</p>'
        assert Page.get(group_id=org['id'], name='legacy').content == source
        app.post(url, params=dict(title='Legacy', name='legacy', content=value, private=False), extra_environ=env)
        assert Page.get(group_id=org['id'], name='legacy').content == value

    @pytest.mark.ckan_config('ckanext.pages.group', True)
    @pytest.mark.ckan_config('ckanext.pages.editor', 'ckeditor')
    def test_shared_action_filters_organizations_only(self, app):
        user = factories.Sysadmin()
        org = factories.Organization()
        group = factories.Group()
        source = '<script type="application/json">[1]</script><p>Weather</p>'
        for owner in (org['id'], group['id'], None):
            helpers.call_action(
                'ckanext_pages_update', {'user': user['name']}, org_id=owner,
                name='weather', title='Weather', content=source, private=False,
            )
            saved = Page.get(group_id=owner, name='weather')
            assert saved.content == ('<p>Weather</p>' if owner == org['id'] else source)

    @pytest.mark.ckan_config('ckanext.pages.organization', True)
    @pytest.mark.ckan_config('ckanext.pages.editor', 'medium')
    def test_medium_uses_clean_html_and_escapes_its_hidden_input(self, app):
        user = factories.Sysadmin()
        org = factories.Organization()
        source = '<p title="Forecast">Weather</p>'
        helpers.call_action(
            'ckanext_org_pages_update', {'user': user['name']}, org_id=org['id'],
            name='weather', title='Weather', content=source + '<script src="/chart.js"></script>',
        )
        url = toolkit.url_for('pages.organization_pages_edit', id=org['name'], page='weather')
        response = app.get(url, status=200, extra_environ={'REMOTE_USER': user['name'].encode('ascii')})
        form = html.fromstring(response.body)
        assert form.find('.//input[@name="content"]').get('value') == source
        assert form.get_element_by_id('field-content-editor').find('p').get('title') == 'Forecast'

    @pytest.mark.ckan_config('ckanext.pages.organization', True)
    @pytest.mark.ckan_config('ckanext.pages.editor', '')
    @pytest.mark.ckan_config('ckanext.pages.allow_html', False)
    def test_organization_markdown_keeps_html_disabled(self, app):
        user = factories.Sysadmin()
        org = factories.Organization()
        helpers.call_action(
            'ckanext_org_pages_update', {'user': user['name']},
            org_id=org['id'], name='forecast', title='Forecast',
            content='**Forecast**\n\n<a href="/weather">Weather</a>',
            private=False,
        )

        url = toolkit.url_for('pages.organization_pages_show',
                              id=org['name'], page='forecast')
        response = app.get(url, status=200)
        assert '<strong>Forecast</strong>' in response.body
        assert 'Weather' in response.body
        assert '<a href="/weather">' not in response.body

    @pytest.mark.ckan_config('ckanext.pages.organization', True)
    @pytest.mark.ckan_config('ckanext.pages.editor', '')
    @pytest.mark.ckan_config('ckanext.pages.allow_html', True)
    def test_organization_markdown_scopes_allowed_html(self, app):
        user = factories.Sysadmin()
        org = factories.Organization()
        helpers.call_action(
            'ckanext_org_pages_update', {'user': user['name']},
            org_id=org['id'], name='forecast', title='Forecast',
            content='**Forecast**\n\n<style>body strong {color: navy}</style>\n\n<script src="/chart.js"></script>',
            private=False,
        )

        url = toolkit.url_for('pages.organization_pages_show',
                              id=org['name'], page='forecast')
        response = app.get(url, status=200)
        assert '<strong>Forecast</strong>' in response.body
        assert '@scope (.ckanext-pages-org-article)' in response.body
        assert ':scope strong {color: navy}' in response.body
        assert '/chart.js' not in response.body

    def test_group_pages_index(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        group = factories.Group()
        endpoint = 'pages.group_pages_index'
        url = toolkit.url_for(endpoint, id=group['id'])
        response = app.get(url, status=200, extra_environ=env)
        assert '<h1 class="page-heading page-list-header">Pages</h1>' in response.body
        assert 'Add page</a>' in response.body

    def test_unicode(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        page = 'test_html_page_div'
        response = app.post(
            url=toolkit.url_for('pages_edit', page=page),
            params={
                'title': u'Tïtlé'.encode('utf-8'),
                'name': 'page_unicode',
                'content': u'Çöñtéñt'.encode('utf-8'),
                'order': 1,
                'private': False,
            },
            extra_environ=env,
        )

        assert u'<p>Çöñtéñt</p>' in response.get_data(as_text=True)
        assert u'<title>Tïtlé - CKAN</title>' in response.get_data(as_text=True)
        assert u'<a href="/pages/page_unicode">Tïtlé</a>' in response.get_data(as_text=True)
        assert u'<h1 class="page-heading">Tïtlé</h1>' in response.get_data(as_text=True)

    def test_pages_saves_custom_schema_fields(self, app):
        user = factories.Sysadmin()
        context = {'user': user['name']}

        mock_schema = schema.default_pages_schema()
        mock_schema.update({
            'new_field': [toolkit.get_validator('ignore_missing')],
        })

        with mock.patch('ckanext.pages.actions.update_pages_schema', return_value=mock_schema):
            helpers.call_action(
                'ckanext_pages_update',
                context=context,
                title='Page Title',
                name='page_name',
                page='page_name',
                new_field='new_field_value',
                content='test',
            )

        pages = helpers.call_action('ckanext_pages_list', context)
        assert pages[0]['new_field'] == 'new_field_value'

    def test_cannot_create_page_with_same_name(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}
        page = 'test_page'
        response = app.post(
            url=toolkit.url_for('pages.new', page=page),
            params={
                'title': 'Page Title',
                'name': 'page_name',
                'private': False,
            },
            extra_environ=env,
        )
        assert '<h1 class="page-heading">Page Title</h1>' in response.body

        response = app.post(
            url=toolkit.url_for('pages.new', page=page),
            params={
                'title': 'Page Title',
                'name': 'page_name',
                'private': False,
            },
            extra_environ=env,
        )

        assert '<div class="flash-messages">' in response.body
        assert 'Page name already exists' in response.body

    def test_revisions_page(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}

        helpers.call_action(
            "ckanext_pages_update",
            {"user": user["name"]},
            name="page_name",
            title="New Page",
            content="This is a test content",
        )

        response = app.get(
            toolkit.url_for('pages.pages_revisions', page="page_name"),
            status=200, extra_environ=env)

        assert '<span class="badge badge-inverse">Active Revision</span>' in response.body

        response = app.get(
            toolkit.url_for('pages.pages_revisions', page="page_name1"),
            status=404, extra_environ=env)

        assert '404 Not Found' in response.body

        if toolkit.check_ckan_version(min_version="2.10.0"):
            response = app.get(
                toolkit.url_for('pages.pages_revisions', page="page_name"),
                status=401)

            assert '<h1>401 Unauthorized</h1>' in response.body
        else:
            response = app.get(
                toolkit.url_for('pages.pages_revisions', page="page_name")
            )
            assert '<h1 class="page-heading">Login</h1>' in response.body

    def test_revision_preview_page(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}

        helpers.call_action(
            "ckanext_pages_update",
            {"user": user["name"]},
            name="page_name",
            title="New Page",
            content="This is a test content",
        )

        page = helpers.call_action("ckanext_pages_show", {}, page="page_name")

        revision_id = [i for i in page['revisions']][0]

        response = app.get(
            toolkit.url_for(
                'pages.pages_revisions_preview',
                page="page_name",
                revision=revision_id),
            status=200, extra_environ=env)

        assert '<p>This is a test content</p>' in response.body

        response = app.get(
            toolkit.url_for(
                'pages.pages_revisions_preview',
                page="page_name",
                revision=revision_id + '1'),
            status=404, extra_environ=env)

        assert '404 Not Found' in response.body

        if toolkit.check_ckan_version(min_version="2.10.0"):
            response = app.get(
                toolkit.url_for(
                    'pages.pages_revisions_preview',
                    page="page_name",
                    revision=revision_id),
                status=401)

            assert '<h1>401 Unauthorized</h1>' in response.body
        else:
            response = app.get(
                toolkit.url_for(
                    'pages.pages_revisions_preview',
                    page="page_name",
                    revision=revision_id),
            )
            assert '<h1 class="page-heading">Login</h1>' in response.body

    def test_revision_restore_page(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}

        helpers.call_action(
            "ckanext_pages_update",
            {"user": user["name"]},
            name="page_name",
            title="New Page",
            content="This is a test content",
        )

        helpers.call_action(
            "ckanext_pages_update",
            {"user": user["name"]},
            name="page_name",
            title="New Page Updated",
            content="This is a test content updated",
            page="page_name",
        )

        page = helpers.call_action("ckanext_pages_show", {}, page="page_name")

        assert page['content'] == 'This is a test content updated'

        revisions = page['revisions']

        sorted_revisions = OrderedDict(reversed(sorted(
                revisions.items(),
                key=lambda x: datetime.datetime.timestamp(
                    datetime.datetime.fromisoformat(x[1]['created'])
                    )
        )))

        last_revision = sorted_revisions.popitem()
        response = app.get(
            toolkit.url_for(
                'pages.pages_revision_restore',
                page="page_name",
                revision=last_revision[0]),
            status=200, extra_environ=env)

        assert 'Content from revision created on' in response.body

        response = app.get(
            toolkit.url_for(
                'pages.pages_revision_restore',
                page="page_name",
                revision=last_revision[0] + '1'),
            status=200, extra_environ=env)

        assert 'Bad values, please make sure that provided values exist' in response.body

        if toolkit.check_ckan_version(min_version="2.10.0"):
            response = app.get(
                toolkit.url_for(
                    'pages.pages_revision_restore',
                    page="page_name",
                    revision=last_revision[0]),
                status=401)

            assert '<h1>401 Unauthorized</h1>' in response.body
        else:
            response = app.get(
                toolkit.url_for(
                    'pages.pages_revision_restore',
                    page="page_name",
                    revision=last_revision[0]),
            )

            assert '<h1 class="page-heading">Login</h1>' in response.body

    def test_revisions_blog(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}

        helpers.call_action(
            "ckanext_pages_update",
            {"user": user["name"]},
            name="blog_name",
            title="New Blog",
            content="This is a test content",
            page_type="blog",
            publish_date="2024-10-15"
        )

        response = app.get(
            toolkit.url_for('pages.blog_revisions', page="blog_name"),
            status=200, extra_environ=env)

        assert '<span class="badge badge-inverse">Active Revision</span>' in response.body

        response = app.get(
            toolkit.url_for('pages.blog_revisions', page="blog_name1"),
            status=404, extra_environ=env)

        assert '404 Not Found' in response.body

        if toolkit.check_ckan_version(min_version="2.10.0"):
            response = app.get(
                toolkit.url_for('pages.blog_revisions', page="blog_name"),
                status=401)

            assert '<h1>401 Unauthorized</h1>' in response.body
        else:
            response = app.get(
                toolkit.url_for('pages.blog_revisions', page="blog_name"),
            )

            assert '<h1 class="page-heading">Login</h1>' in response.body

    def test_revision_preview_blog(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}

        helpers.call_action(
            "ckanext_pages_update",
            {"user": user["name"]},
            name="blog_name",
            title="New Blog",
            content="This is a test content",
            page_type="blog",
            publish_date="2024-10-15"
        )

        page = helpers.call_action("ckanext_pages_show", {}, page="blog_name")

        revision_id = [i for i in page['revisions']][0]

        response = app.get(
            toolkit.url_for(
                'pages.blog_revisions_preview',
                page="blog_name",
                revision=revision_id),
            status=200, extra_environ=env)

        assert '<p>This is a test content</p>' in response.body

        response = app.get(
            toolkit.url_for(
                'pages.blog_revisions_preview',
                page="blog_name",
                revision=revision_id + '1'),
            status=404, extra_environ=env)

        assert '404 Not Found' in response.body

        if toolkit.check_ckan_version(min_version="2.10.0"):
            response = app.get(
                toolkit.url_for(
                    'pages.blog_revisions_preview',
                    page="blog_name",
                    revision=revision_id),
                status=401)

            assert '<h1>401 Unauthorized</h1>' in response.body
        else:
            response = app.get(
                toolkit.url_for(
                    'pages.blog_revisions_preview',
                    page="blog_name",
                    revision=revision_id),
            )
            assert '<h1 class="page-heading">Login</h1>' in response.body

    def test_revision_restore_blog(self, app):
        user = factories.Sysadmin()
        env = {'REMOTE_USER': user['name'].encode('ascii')}

        helpers.call_action(
            "ckanext_pages_update",
            {"user": user["name"]},
            name="blog_name",
            title="New Blog",
            content="This is a test content",
            page_type="blog",
            publish_date="2024-10-15"
        )

        helpers.call_action(
            "ckanext_pages_update",
            {"user": user["name"]},
            name="blog_name",
            title="New Blog Updated",
            content="This is a test content updated",
            page="blog_name",
            page_type="blog",
            publish_date="2024-10-15"
        )

        page = helpers.call_action("ckanext_pages_show", {}, page="blog_name")

        assert page['content'] == 'This is a test content updated'

        revisions = page['revisions']

        sorted_revisions = OrderedDict(reversed(sorted(
                revisions.items(),
                key=lambda x: datetime.datetime.timestamp(
                    datetime.datetime.fromisoformat(x[1]['created'])
                    )
        )))

        last_revision = sorted_revisions.popitem()

        response = app.get(
            toolkit.url_for(
                'pages.blog_revision_restore',
                page="blog_name",
                revision=last_revision[0]),
            status=200, extra_environ=env)

        assert 'Content from revision created on' in response.body

        response = app.get(
            toolkit.url_for(
                'pages.blog_revision_restore',
                page="blog_name",
                revision=last_revision[0] + '1'),
            status=200, extra_environ=env)

        assert 'Bad values, please make sure that provided values exist' in response.body

        if toolkit.check_ckan_version(min_version="2.10.0"):
            response = app.get(
                toolkit.url_for(
                    'pages.blog_revision_restore',
                    page="blog_name",
                    revision=last_revision[0]),
                status=401)

            assert '<h1>401 Unauthorized</h1>' in response.body
        else:
            response = app.get(
                toolkit.url_for(
                    'pages.blog_revision_restore',
                    page="blog_name",
                    revision=last_revision[0]),
            )

            assert '<h1 class="page-heading">Login</h1>' in response.body
