from unittest.mock import patch

import pytest

import ckan.plugins as p

@pytest.fixture
def clean_db(reset_db, migrate_db_for):
    reset_db()
    if p.get_plugin('harvest'):
        # Keep Alembic from disabling loggers used by later tests.
        with patch("logging.config.fileConfig"):
            migrate_db_for('harvest')
