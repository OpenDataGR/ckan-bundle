import threading
from unittest.mock import patch

import pytest

from ckanext.archiver.tests.mock_flask_server import create_app


@pytest.fixture(scope='session', autouse=True)
def client():
    app = create_app()
    port = 9091
    thread = threading.Thread(target=lambda: app.run(debug=True, port=port, use_reloader=False))
    thread.daemon = True
    thread.start()

    yield "http://127.0.0.1:" + str(port)


@pytest.fixture
def azure_uploads(monkeypatch, tmp_path):
    """Capture the blob destination and payload without contacting Azure."""
    # Import after CKAN has loaded its config so the User-Agent is valid.
    from ckanext.archiver import default_settings

    monkeypatch.setattr(default_settings, 'ARCHIVE_DIR', str(tmp_path / 'archive'))
    uploads = []

    def upload_stream(file_stream, blob_path):
        # Azure treats a string as blob content, even when it is a file path.
        if isinstance(file_stream, str):
            content = file_stream.encode('utf-8')
        elif isinstance(file_stream, bytes):
            content = file_stream
        else:
            content = file_stream.read()
        uploads.append((blob_path, content))

    with patch('ckanext.archiver.tasks.AzureResourceUploader', autospec=True) as uploader:
        uploader.return_value.upload_stream.side_effect = upload_stream
        yield uploads
