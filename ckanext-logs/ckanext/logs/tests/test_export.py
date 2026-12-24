from io import BytesIO
from zipfile import ZipFile

import pytest

import ckan.plugins.toolkit as tk
from ckan.tests import factories


pytestmark = [
    pytest.mark.ckan_config("ckan.plugins", "tables logs"),
    pytest.mark.usefixtures("with_plugins", "clean_db"),
]


def test_export_requires_sysadmin_and_includes_only_ckan_logs(app, tmp_path, monkeypatch):
    monkeypatch.setitem(tk.config, "ckanext.logs.logs_path", str(tmp_path))
    (tmp_path / "ckan-error.log").write_bytes(b"latest")
    (tmp_path / "ckan-error.log.1").write_bytes(b"earlier")
    (tmp_path / "other.log").write_bytes(b"unrelated")

    url = tk.url_for("logs.download")
    user = factories.UserWithToken()
    app.get(url, headers={"Authorization": user["token"]}, status=403)

    admin = factories.SysadminWithToken()
    response = app.get(url, headers={"Authorization": admin["token"]}, status=200)
    with ZipFile(BytesIO(response.get_data())) as archive:
        assert sorted(archive.namelist()) == ["ckan-error.log", "ckan-error.log.1"]
        assert archive.read("ckan-error.log") == b"latest"
        assert archive.read("ckan-error.log.1") == b"earlier"
