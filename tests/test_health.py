"""Tests for the health endpoint and docs availability."""

from __future__ import annotations

from backend.config import settings
from backend.database.database import init_db
from backend.database.models import Dataset


def test_health_endpoint(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "AI CSV Analyzer"
    assert body["database"].startswith("sqlite")


def test_health_is_degraded_when_database_check_fails():
    from backend.api.health import health_check

    class FailingDb:
        def execute(self, _query):
            raise OSError("database unavailable")

    response = health_check(FailingDb())
    assert response.status == "degraded"


def test_development_non_loopback_host_emits_warning(monkeypatch, caplog):
    from backend.main import _warn_if_development_host_exposed

    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setenv("HOST", "0.0.0.0")
    with caplog.at_level("WARNING", logger="ai_csv_analyzer.main"):
        _warn_if_development_host_exposed()
    assert "non-loopback HOST=0.0.0.0" in caplog.text


def test_database_initialization(client):
    """The SQLite database initializes automatically (tables exist)."""
    init_db()
    from sqlalchemy import inspect

    from backend.database.database import engine

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert {"datasets", "analysis_results", "chat_sessions", "chat_messages"} <= tables


def test_docs_available(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200


def test_root_serves_frontend(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "AI CSV Analyzer" in response.text


def test_static_assets(client):
    assert client.get("/static/css/style.css").status_code == 200
    assert client.get("/static/js/app.js").status_code == 200
    assert client.get("/static/assets/vendor/chart.umd.js").status_code == 200


def test_configured_app_access_token_protects_data_apis(client, monkeypatch):
    monkeypatch.setattr(settings, "app_access_token", "test-shared-token")
    assert client.get("/api/datasets").status_code == 401
    assert client.get(
        "/api/datasets",
        headers={"X-App-Access-Token": "wrong-token"},
    ).status_code == 401
    assert client.get(
        "/api/datasets",
        headers={"X-App-Access-Token": "test-shared-token"},
    ).status_code == 200
    assert client.get("/api/health").status_code == 200


def test_production_data_apis_are_blocked_without_access_token(client, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "app_access_token", None)
    response = client.get("/api/datasets")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ACCESS_TOKEN_NOT_CONFIGURED"


def test_remote_data_apis_are_blocked_without_access_token():
    from fastapi.testclient import TestClient

    from backend.main import app

    with TestClient(app, client=("192.0.2.10", 12345)) as remote_client:
        response = remote_client.get("/api/datasets")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ACCESS_TOKEN_NOT_CONFIGURED"


def test_access_token_does_not_block_cors_preflight(client, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "app_access_token", "test-shared-token")
    response = client.options(
        "/api/datasets",
        headers={
            "Origin": "http://localhost:8000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-app-access-token",
        },
    )
    assert response.status_code == 200
