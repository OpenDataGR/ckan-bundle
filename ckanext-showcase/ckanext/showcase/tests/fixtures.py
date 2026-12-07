import pytest

import ckan.model as model
from ckan.plugins import toolkit


@pytest.fixture
def clean_db(reset_db, migrate_db_for):
    reset_db()
    migrate_db_for("showcase")


@pytest.fixture
def portal_ui(with_plugins, clean_db, migrate_db_for):
    """Prepare the tables read by the portal's actual page templates."""
    from ckanext.matomo.model import init_tables as init_matomo_tables
    from ckanext.qa.model import init_tables as init_qa_tables

    migrate_db_for("activity")
    migrate_db_for("pages")
    init_matomo_tables(model.Session.get_bind())
    init_qa_tables(model.Session.get_bind())


@pytest.fixture(params=[
    "web",
    # Στην αναζήτηση, τις συσχετίσεις και τα στατιστικά, το φίλτρο έγκρισης
    # διαβάζει τον χρήστη από το Flask g. Το portal και το HTTP API παρέχουν
    # αυτό το context. Η απευθείας κλήση εκτός Flask αποτυγχάνει με RuntimeError.
    # Στα scripts και στα jobs της εγκατάστασης δεν εντοπίσαμε τέτοια κλήση.
    # Αν προστεθεί, ενεργοποιούμε ξανά την παρακάτω παράμετρο για τα ίδια τεστ.
    # "direct",
])
def public_search_context(request):
    """Provide the execution context selected for public Showcase searches."""
    if request.param == "direct":
        yield
        return

    app = request.getfixturevalue("app")
    with app.flask_app.test_request_context(
        "/showcase", environ_base={"REMOTE_ADDR": "127.0.0.1"}
    ):
        app.flask_app.preprocess_request()
        yield


@pytest.fixture
def clean_session():
    if toolkit.check_ckan_version(max_version="2.9.0"):
        if hasattr(model.Session, "revision"):
            model.Session.revision = None


@pytest.fixture(autouse=True)
def showcase_outbox(monkeypatch):
    """Collect all Showcase mail locally, including setup and integration tests."""
    from ckanext.showcase.logic import notifications

    messages = []
    monkeypatch.setattr(notifications, "mail_recipient", lambda **message: messages.append(message))
    return messages
