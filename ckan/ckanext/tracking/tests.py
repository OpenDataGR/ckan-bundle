import csv
import datetime

import pytest
import ckan.lib.helpers as h
import ckan.model as model

from ckan.lib import search
from ckan.tests import factories
from ckan.tests.helpers import call_action
from ckanext.tracking import middleware
from ckanext.tracking.model import TrackingRaw, TrackingSummary


@pytest.fixture
def export(cli, tmp_path):
    """Run `ckan tracking export` and read the header and data rows."""
    from ckanext.tracking.cli.tracking import tracking

    path = tmp_path / "report.csv"

    def exporter():
        # Limit the summary refresh to the days covered by the test traffic.
        start = datetime.date.today() - datetime.timedelta(days=1)
        result = cli.invoke(
            tracking,
            ["export", str(path), start.isoformat()],
            catch_exceptions=False,
        )
        assert result.exit_code == 0, result.output
        with path.open(newline="") as stream:
            return list(csv.reader(stream))

    return exporter


@pytest.fixture
def showcase():
    package = factories.Dataset(name="demo-app", type="showcase")
    yield package
    # Other tests can render search results without the showcase routes.
    search.clear(package["id"])


@pytest.fixture
def track(app):
    """Post some data to /_tracking directly.

    This simulates what's supposed when you view a page with tracking
    enabled (an ajax request posts to /_tracking).

    """

    def func(url, type_="page", ip="199.204.138.90", browser="firefox"):
        params = {"url": url, "type": type_}
        environ_overrides = {
            "HTTP_USER_AGENT": browser,
            "REMOTE_ADDR": ip,
            "HTTP_ACCEPT_LANGUAGE": "en",
            "HTTP_ACCEPT_ENCODING": "gzip, deflate",
        }
        return app.post(
            "/_tracking", params=params, environ_overrides=environ_overrides
        )

    return func


def update_tracking_summary():
    """Update CKAN's tracking summary data.

    This simulates calling `paster tracking update` on the command line.

    """
    # FIXME: Can this be done as more of a functional test where we
    # actually test calling the command and passing the args? By calling
    # the method directly, we're not testing the command-line parsing.
    from ckanext.tracking.cli.tracking import update_all

    date = (datetime.datetime.now() - datetime.timedelta(days=1)).strftime(
        "%Y-%m-%d"
    )
    update_all(start_date=date)


@pytest.mark.ckan_config("ckan.root_path", "/foo/{{LANG}}")
@pytest.mark.ckan_config("ckan.plugins", "tracking")
@pytest.mark.usefixtures("with_plugins", "clean_db", "app")
class TestTracking(object):
    def test_tracking_endpoint_returns_no_content(self, track):
        response = track("/about")

        assert response.status_code == 204

    @pytest.mark.parametrize(
        "tracking_type",
        (
            "expr 9000792500 - 947221",
            "response.write(9650088*9963545)",
            "unknown",
        ),
    )
    def test_tracking_endpoint_rejects_unknown_types(
        self, track, tracking_type
    ):
        response = track("/data-service", type_=tracking_type)

        assert response.status_code == 400
        assert model.Session.query(TrackingRaw).count() == 0

    def test_tracking_endpoint_accepts_empty_homepage_url(self, track):
        response = track("")

        assert response.status_code == 204
        assert model.Session.query(TrackingRaw).filter_by(url="").count() == 1

    @pytest.mark.parametrize(
        "params",
        ({}, {"url": "/about"}, {"type": "page"}),
    )
    def test_tracking_endpoint_rejects_missing_fields(self, app, params):
        response = app.post("/_tracking", params=params)

        assert response.status_code == 400
        assert model.Session.query(TrackingRaw).count() == 0

    def test_tracking_endpoint_tolerates_empty_client_headers(self, app):
        response = app.post(
            "/_tracking",
            params={"url": "/about", "type": "page"},
            environ_overrides={
                "HTTP_USER_AGENT": "",
                "REMOTE_ADDR": "",
                "HTTP_ACCEPT_LANGUAGE": "",
                "HTTP_ACCEPT_ENCODING": "",
            },
        )

        assert response.status_code == 204

    def test_tracking_db_failure_does_not_poison_session(
        self, app, monkeypatch, track
    ):
        # Reproduces the production incident: a tracking_type longer than
        # the varchar(10) column fails at flush time with
        # StringDataRightTruncation. Bypass the type validation so the
        # failure reaches the database.
        long_type = "response.write(9650088*9963545)"
        monkeypatch.setattr(
            middleware, "ALLOWED_TRACKING_TYPES", frozenset([long_type])
        )

        response = track("/data-service", type_=long_type)
        # Production servers close the response after sending it, which is
        # when deferred callbacks used to run. The test client does not do
        # this on its own.
        response.close()

        assert response.status_code == 204
        assert model.Session().is_active
        assert model.Session.query(TrackingRaw).count() == 0
        assert app.get("/api/3/action/package_list").status_code == 200
        assert app.get("/dataset/").status_code == 200

    def test_package_with_0_views(self):
        package = factories.Dataset()

        # The API should return 0 recent views and 0 total views for the
        # unviewed package.
        package = call_action("package_show", id=package["name"])
        tracking_summary = package["tracking_summary"]
        assert tracking_summary["recent"] == 0, (
            "A package that has not "
            "been viewed should have 0 "
            "recent views"
        )
        assert tracking_summary["total"] == 0, (
            "A package that has not "
            "been viewed should have 0 "
            "total views"
        )

    def test_resource_with_0_views(self):
        package = factories.Dataset()
        resource = factories.Resource(package_id=package["id"])

        # The package_show() API should return 0 recent views and 0 total
        # views for the unviewed resource.
        package = call_action("package_show", id=package["name"])
        assert len(package["resources"]) == 1
        resource = package["resources"][0]
        tracking_summary = resource["tracking_summary"]
        assert tracking_summary["recent"] == 0, (
            "A resource that has not "
            "been viewed should have 0 "
            "recent views"
        )
        assert tracking_summary["total"] == 0, (
            "A resource that has not "
            "been viewed should have 0 "
            "total views"
        )

        # The resource_show() API should return 0 recent views and 0 total
        # views for the unviewed resource.
        resource = call_action("resource_show", id=resource["id"])
        tracking_summary = resource["tracking_summary"]
        assert tracking_summary["recent"] == 0, (
            "A resource that has not "
            "been viewed should have 0 "
            "recent views"
        )
        assert tracking_summary["total"] == 0, (
            "A resource that has not "
            "been viewed should have 0 "
            "total views"
        )

    def test_package_with_one_view(self, track):
        package = factories.Dataset()
        resource = factories.Resource(package_id=package["id"])

        url = h.url_for("dataset.read", id=package["name"])
        track(url)

        update_tracking_summary()

        package = call_action("package_show", id=package["name"])
        tracking_summary = package["tracking_summary"]
        assert tracking_summary["recent"] == 1, (
            "A package that has been "
            "viewed once should have 1 "
            "recent view."
        )
        assert tracking_summary["total"] == 1, (
            "A package that has been "
            "viewed once should have 1 "
            "total view"
        )

        assert len(package["resources"]) == 1
        resource = package["resources"][0]
        tracking_summary = resource["tracking_summary"]
        assert tracking_summary["recent"] == 0, (
            "Viewing a package should "
            "not increase the recent "
            "views of the package's "
            "resources"
        )
        assert tracking_summary["total"] == 0, (
            "Viewing a package should "
            "not increase the total views "
            "of the package's resources"
        )

    def test_resource_with_one_preview(self, track):
        package = factories.Dataset()
        resource = factories.Resource(package_id=package["id"])
        url = h.url_for(
            "{}_resource.read".format(package["type"]),
            id=package["name"], resource_id=resource["id"]
        )
        track(url)

        update_tracking_summary()

        package = call_action("package_show", id=package["name"])
        assert len(package["resources"]) == 1
        resource = package["resources"][0]

        assert package["tracking_summary"]["recent"] == 0, (
            "Previewing a "
            "resource should "
            "not increase the "
            "package's recent "
            "views"
        )
        assert package["tracking_summary"]["total"] == 0, (
            "Previewing a "
            "resource should "
            "not increase the "
            "package's total "
            "views"
        )
        # Yes, previewing a resource does _not_ increase its view count.
        assert resource["tracking_summary"]["recent"] == 0, (
            "Previewing a "
            "resource should "
            "not increase "
            "the resource's "
            "recent views"
        )
        assert resource["tracking_summary"]["total"] == 0, (
            "Previewing a "
            "resource should "
            "not increase the "
            "resource's "
            "recent views"
        )

    def test_resource_with_one_download(self, track):
        package = factories.Dataset()
        resource = factories.Resource(package_id=package["id"])

        track(resource["url"], type_="resource")
        update_tracking_summary()
        package = call_action("package_show", id=package["name"])
        assert len(package["resources"]) == 1
        resource = package["resources"][0]
        assert package["tracking_summary"]["recent"] == 0, (
            "Downloading a resource should not increase the package's recent "
            "views"
        )
        assert package["tracking_summary"]["total"] == 0, (
            "Downloading a resource should not increase the package's total "
            "views"
        )
        assert resource["tracking_summary"]["recent"] == 1, (
            "Downloading a resource should increase the resource's recent "
            "views"
        )
        assert resource["tracking_summary"]["total"] == 1, (
            "Downloading a resource should increase the resource's total "
            "views"
        )

        # The resource_show() API should return the same result.
        resource = call_action("resource_show", id=resource["id"])
        tracking_summary = resource["tracking_summary"]
        assert tracking_summary["recent"] == 1, (
            "Downloading a resource should increase the resource's recent "
            "views"
        )
        assert tracking_summary["total"] == 1, (
            "Downloading a resource should increase the resource's total "
            "views"
        )

    @pytest.mark.usefixtures("clean_db")
    def test_view_page(self, track):

        # Visit the front page.
        track(url="", type_="page")
        # Visit the /organization page.
        track(url="/organization", type_="page")
        # Visit the /about page.
        track(url="/about", type_="page")

        update_tracking_summary()
        # There's no way to export page-view (as opposed to resource or
        # dataset) tracking summaries, eg. via the api or a paster command, the
        # only way we can check them is through the model directly.
        import ckan.model as model
        from ckanext.tracking.model import TrackingSummary

        for url in ("", "/organization", "/about"):
            q = model.Session.query(TrackingSummary)
            q = q.filter_by(url=url)
            tracking_summary = q.one()
            assert tracking_summary.count == 1, (
                "Viewing a page should " "increase the page's view " "count"
            )
            # For pages (as opposed to datasets and resources) recent_views and
            # running_total always stay at 1. Shrug.
            assert (
                tracking_summary.recent_views == 0
            ), "recent_views for a page is always 0"
            assert (
                tracking_summary.running_total == 0
            ), "running_total for a page is always 0"

    @pytest.mark.usefixtures("clean_db")
    def test_package_with_many_views(self, track):

        package = factories.Dataset()
        resource = factories.Resource(package_id=package["id"])
        url = h.url_for("dataset.read", id=package["name"])

        # View the package three times from different IPs.
        track(url, ip="111.222.333.44")
        track(url, ip="111.222.333.55")
        track(url, ip="111.222.333.66")

        update_tracking_summary()

        package = call_action("package_show", id=package["name"])
        tracking_summary = package["tracking_summary"]
        assert tracking_summary["recent"] == 3, (
            "A package that has been viewed 3 times recently should have 3 "
            "recent views"
        )
        assert (
            tracking_summary["total"] == 3
        ), "A package that has been viewed 3 times should have 3 total views"

        assert len(package["resources"]) == 1
        resource = package["resources"][0]
        tracking_summary = resource["tracking_summary"]
        assert tracking_summary["recent"] == 0, (
            "Viewing a package should not increase the recent views of the "
            "package's resources"
        )
        assert tracking_summary["total"] == 0, (
            "Viewing a package should not increase the total views of the "
            "package's resources"
        )

    def test_resource_with_many_downloads(self, track):

        package = factories.Dataset()
        resource = factories.Resource(package_id=package["id"])
        url = resource["url"]

        # Download the resource three times from different IPs.
        track(url, type_="resource", ip="111.222.333.44")
        track(url, type_="resource", ip="111.222.333.55")
        track(url, type_="resource", ip="111.222.333.66")

        update_tracking_summary()

        package = call_action("package_show", id=package["name"])

        assert len(package["resources"]) == 1
        resource = package["resources"][0]
        tracking_summary = resource["tracking_summary"]
        assert tracking_summary["recent"] == 3, (
            "A resource that has been downloaded 3 times recently should have "
            "3 recent downloads"
        )
        assert tracking_summary["total"] == 3, (
            "A resource that has been downloaded 3 times should have 3 total "
            "downloads"
        )

        tracking_summary = package["tracking_summary"]
        assert tracking_summary["recent"] == 0, (
            "Downloading a resource should not increase the resource's "
            "package's recent views"
        )
        assert tracking_summary["total"] == 0, (
            "Downloading a resource should not increase the resource's "
            "package's total views"
        )

    @pytest.mark.usefixtures("clean_db")
    def test_page_with_many_views(self, track):

        # View each page three times, from three different IPs.
        for ip in ("111.111.11.111", "222.222.22.222", "333.333.33.333"):
            # Visit the front page.
            track(url="", type_="page", ip=ip)
            # Visit the /organization page.
            track(url="/organization", type_="page", ip=ip)
            # Visit the /about page.
            track(url="/about", type_="page", ip=ip)

        update_tracking_summary()

        # There's no way to export page-view (as opposed to resource or
        # dataset) tracking summaries, eg. via the api or a paster command, the
        # only way we can check them if through the model directly.
        import ckan.model as model
        from ckanext.tracking.model import TrackingSummary

        for url in ("", "/organization", "/about"):
            q = model.Session.query(TrackingSummary)
            q = q.filter_by(url=url)
            tracking_summary = q.one()
            assert tracking_summary.count == 3, (
                "A page that has been viewed three times should have view "
                "count 3"
            )
            # For pages (as opposed to datasets and resources) recent_views and
            # running_total always stay at 1. Shrug.
            assert tracking_summary.recent_views == 0, (
                "recent_views for " "pages is always 0"
            )
            assert tracking_summary.running_total == 0, (
                "running_total for " "pages is always 0"
            )

    def test_dataset_view_count_throttling(self, track):
        """If the same user visits the same dataset multiple times on the same
        day, only one view should get counted.

        """

        package = factories.Dataset()
        factories.Resource(package_id=package["id"])
        url = h.url_for("dataset.read", id=package["name"])

        # Visit the dataset three times from the same IP.
        track(url)
        track(url)
        track(url)

        update_tracking_summary()

        package = call_action("package_show", id=package["name"])

        tracking_summary = package["tracking_summary"]
        assert tracking_summary["recent"] == 1, (
            "Repeat dataset views should " "not add to recent views " "count"
        )
        assert tracking_summary["total"] == 1, (
            "Repeat dataset views should " "not add to total views count"
        )

    def test_resource_download_count_throttling(self, track):
        """If the same user downloads the same resource multiple times on the
        same day, only one view should get counted.

        """

        package = factories.Dataset()
        resource = factories.Resource(package_id=package["id"])

        # Download the resource three times from the same IP.
        track(resource["url"], type_="resource")
        track(resource["url"], type_="resource")
        track(resource["url"], type_="resource")

        update_tracking_summary()

        resource = call_action("resource_show", id=resource["id"])
        tracking_summary = resource["tracking_summary"]
        assert (
            tracking_summary["recent"] == 1
        ), "Repeat resource downloads should not add to recent views count"
        assert (
            tracking_summary["total"] == 1
        ), "Repeat resource downloads should not add to total views count"

    @pytest.mark.usefixtures("clean_index", "clean_db")
    def test_sorting_datasets_by_recent_views(self, track):
        # FIXME: Have some datasets with different numbers of recent and total
        # views, to make this a better test.

        d1 = factories.Dataset()
        d2 = factories.Dataset()
        d3 = factories.Dataset()

        url = h.url_for("dataset.read", id=d1["name"])
        track(url)

        url = h.url_for("dataset.read", id=d2["name"])
        track(url, ip="111.11.111.111")
        track(url, ip="222.22.222.222")

        url = h.url_for("dataset.read", id=d3["name"])
        track(url, ip="111.11.111.111")
        track(url, ip="222.22.222.222")
        track(url, ip="333.33.333.333")

        update_tracking_summary()

        response = call_action("package_search", sort="views_recent desc")
        assert response["count"] == 3
        assert response["sort"] == "views_recent desc"
        packages = response["results"]
        assert packages[0]["name"] == d3["name"]
        assert packages[1]["name"] == d2["name"]
        assert packages[2]["name"] == d1["name"]

    @pytest.mark.usefixtures("clean_db", "clean_index")
    def test_sorting_datasets_by_total_views(self, track):
        # FIXME: Have some datasets with different numbers of recent and total
        # views, to make this a better test.

        factories.Dataset(name="consider_phlebas")
        factories.Dataset(name="the_player_of_games")
        factories.Dataset(name="use_of_weapons")

        url = h.url_for("dataset.read", id="consider_phlebas")
        track(url)

        url = h.url_for("dataset.read", id="the_player_of_games")
        track(url, ip="111.11.111.111")
        track(url, ip="222.22.222.222")

        url = h.url_for("dataset.read", id="use_of_weapons")
        track(url, ip="111.11.111.111")
        track(url, ip="222.22.222.222")
        track(url, ip="333.33.333.333")

        update_tracking_summary()

        response = call_action("package_search", sort="views_total desc")
        assert response["count"] == 3
        assert response["sort"] == "views_total desc"
        packages = response["results"]
        assert packages[0]["name"] == "use_of_weapons"
        assert packages[1]["name"] == "the_player_of_games"
        assert packages[2]["name"] == "consider_phlebas"

    def test_export(self, track, export):
        """Export only viewed datasets, ordered by descending total views."""
        admin = factories.Sysadmin()

        package_1 = factories.Dataset(user=admin)
        package_2 = factories.Dataset(user=admin, name="another_package")
        factories.Dataset(user=admin, name="unviewed_package")

        # View the package_1 three times from different IPs.
        url = h.url_for("dataset.read", id=package_1["name"])
        track(url, ip="111.222.333.44")
        track(url, ip="111.222.333.55")
        track(url, ip="111.222.333.66")

        # View the package_2 twice from different IPs.
        url = h.url_for("dataset.read", id=package_2["name"])
        track(url, ip="111.222.333.44")
        track(url, ip="111.222.333.55")

        assert export() == [
            [
                "dataset id",
                "dataset name",
                "total views",
                "recent views (last 2 weeks)",
            ],
            [package_1["id"], package_1["name"], "3", "3"],
            [package_2["id"], package_2["name"], "2", "2"],
        ]

    def test_recent_views_include_dataset_name(self, track):
        from ckanext.tracking.cli.tracking import ViewCount, _recent_views

        package = factories.Dataset()
        track(h.url_for("dataset.read", id=package["name"]))
        update_tracking_summary()

        since = datetime.date.today() - datetime.timedelta(days=14)
        assert _recent_views(since) == [
            ViewCount(package["id"], package["name"], 1)
        ]

    def test_export_without_recent_views(self, export):
        package = factories.Dataset()
        TrackingSummary.create(
            url=h.url_for("dataset.read", id=package["name"]),
            package_id=package["id"],
            tracking_type="page",
            count=4,
            running_total=4,
            recent_views=4,
            tracking_date=datetime.date.today() - datetime.timedelta(days=30),
        )

        assert export()[1:] == [[package["id"], package["name"], "4", "0"]]

    def test_export_showcase_and_ignore_unmatched_urls(self, track, export, showcase):
        track("/foo/showcase/" + showcase["name"])
        track("/foo/about")
        track("/foo/dataset/unknown-dataset")
        track("https://example.org/sample.csv", type_="resource")
        assert model.Session.query(TrackingRaw).count() == 4

        assert export()[1:] == [[showcase["id"], showcase["name"], "1", "1"]]

    def test_tracking_summary_has_package_id_date_index(self, migrate_db_for):
        import sqlalchemy as sa
        from ckan import model

        migrate_db_for("tracking")
        indexes = {
            index["name"]: index["column_names"]
            for index in sa.inspect(model.meta.engine).get_indexes(
                "tracking_summary"
            )
        }
        assert indexes.get("tracking_summary_package_id_date") == [
            "package_id",
            "tracking_date",
        ]
