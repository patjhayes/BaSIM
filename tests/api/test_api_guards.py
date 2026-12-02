import logging

from fastapi.testclient import TestClient

from src.api.auth_utils import get_current_user
from src.api import legal
from src.api.main import HealthCheckAccessLogFilter, app


def test_eula_accept_path_is_registered_and_requires_authentication():
    response = TestClient(app).post(
        "/api/legal/eula/accept",
        json={"version": "2026-09-02-placeholder"},
    )
    assert response.status_code == 401


def test_eula_accept_succeeds_at_frontend_path(monkeypatch):
    class ProfileUpdate:
        def update(self, values):
            self.values = values
            return self

        def eq(self, *_):
            return self

        def execute(self):
            return type("Response", (), {"data": [self.values]})()

    class AdminClient:
        def table(self, _):
            return ProfileUpdate()

    monkeypatch.setattr(legal, "supabase_admin", AdminClient())
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: {"id": "test-user"})
    response = TestClient(app).post(
        "/api/legal/eula/accept",
        json={"version": "2026-09-02-placeholder"},
    )
    assert response.status_code == 200
    assert response.json() == {"eula_version": "2026-09-02-placeholder", "accepted": True}


def test_robots_txt_disallows_api_crawling():
    response = TestClient(app).get("/robots.txt")
    assert response.status_code == 200
    assert response.text == "User-agent: *\nDisallow: /api/\n"


def test_soil_data_endpoints_require_authentication():
    client = TestClient(app)
    assert client.get("/api/soil-profiles").status_code == 401
    assert client.get("/api/soil-landscape?lat=-31.95&lng=115.86").status_code == 401


def test_health_access_filter_only_suppresses_health_probe_records():
    health = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, "access", ("127.0.0.1", "GET", "/api/health", "1.1", 200), None,
    )
    user_request = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, "access", ("127.0.0.1", "GET", "/api/soil-profiles", "1.1", 200), None,
    )
    access_filter = HealthCheckAccessLogFilter()
    assert access_filter.filter(health) is False
    assert access_filter.filter(user_request) is True
