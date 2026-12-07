# -*- coding: utf-8 -*-

import pytest

from ckan.lib import helpers
from ckan.tests import factories, helpers as test_helpers

from ckanext.showcase.logic.helpers import showcase_get_wysiwyg_editor
from ckanext.showcase.utils import markdown_to_html


@pytest.mark.usefixtures("with_plugins", "clean_db")
class TestUtils(object):

    def test_markdown_to_html(self):
        """Η μετάβαση σε CKEditor πρέπει να καλύπτει και Showcase χωρίς ρητή έγκριση."""
        if showcase_get_wysiwyg_editor() != 'ckeditor':
            pytest.skip(
                'Το Showcase χρησιμοποιεί Markdown. Η μετατροπή σε HTML '
                'ελέγχεται όταν ενεργοποιηθεί ο CKEditor για το Showcase.'
            )

        showcase1 = factories.Dataset(
                type='showcase',
                name='my-showcase',
                notes='# Title')

        showcase2 = factories.Dataset(
            type='showcase',
            name='my-showcase-2',
            notes='# Title 2')

        markdown_to_html()

        for showcase in (showcase1, showcase2):
            migrated = test_helpers.call_action(
                'package_show', context={'ignore_auth': True}, id=showcase['id']
            )
            assert migrated['notes'] == helpers.render_markdown(showcase['notes']), (
                "Η εντολή markdown-to-html δεν μετέτρεψε όπως αναμενόταν την "
                f"περιγραφή του {showcase['name']} (Showcase χωρίς ρητή έγκριση)."
            )
