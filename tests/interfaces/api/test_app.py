"""The composition root: the real app serves the Search and Jobs routes."""

from jobler.interfaces.api.app import create_app


def test_create_app_serves_the_search_and_jobs_routes() -> None:
    # The lifespan is not run: it would read the settings and connect to Postgres.
    app = create_app()

    served_paths = set(app.openapi()["paths"])

    assert served_paths == {"/searches", "/jobs"}
