"""The API's liveness endpoint, which the container healthcheck calls."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from jobler.interfaces.api.health_routes import health_router


def test_health_answers_ok_once_the_app_serves_requests() -> None:
    app = FastAPI()
    app.include_router(health_router)
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
