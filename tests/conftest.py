"""Shared pytest fixtures with an isolated database and upload directory."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

# Configure isolated storage BEFORE importing the application.
_TMP = Path(tempfile.mkdtemp(prefix="ai_csv_analyzer_test_"))
os.environ["APP_ENV"] = "development"
os.environ["DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["UPLOAD_DIR"] = str(_TMP / "uploads")
os.environ["DATA_DIR"] = str(_TMP)
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["APP_ACCESS_TOKEN"] = ""
os.environ["AUTH_REQUIRED"] = "false"
os.environ["ADMIN_EMAIL"] = "admin@tests.local"
os.environ["ADMIN_PASSWORD"] = "test-admin-password-123"
os.environ["LOG_LEVEL"] = "ERROR"
os.environ["REPORTS_DIR"] = str(_TMP / "reports")
# Keep the test environment hermetic: never let a developer .env key leak in.
os.environ["GROQ_API_KEY"] = ""

from backend.main import app  # noqa: E402
from backend.utils.logging import setup_logging  # noqa: E402

setup_logging("ERROR")


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    with TestClient(app, client=("127.0.0.1", 8000)) as test_client:
        yield test_client


@pytest.fixture()
def sample_csv() -> bytes:
    content = (
        "OrderDate,Customer,Product,Category,Quantity,UnitPrice,TotalRevenue\n"
        "2024-01-05,Acme,Widget,Electronics,3,10.0,30.0\n"
        "2024-01-06,Globex,Gadget,Electronics,2,20.0,40.0\n"
        "2024-01-07,Initech,Widget,Electronics,5,10.0,50.0\n"
        "2024-01-08,Acme,Doohickey,Accessories,1,15.0,15.0\n"
        "2024-02-01,Globex,Gadget,Electronics,4,20.0,80.0\n"
        "2024-02-02,Initech,Widget,Electronics,,10.0,30.0\n"
    )
    return content.encode("utf-8")


def upload(client, filename: str = "sales.csv", content: bytes | None = None):
    from fastapi.testclient import TestClient  # noqa: F401

    if content is None:
        content = _default_csv()
    return client.post(
        "/api/datasets/upload",
        files={"file": (filename, content, "text/csv")},
    )


def _default_csv() -> bytes:
    content = (
        "OrderDate,Customer,Product,Category,Quantity,UnitPrice,TotalRevenue\n"
        "2024-01-05,Acme,Widget,Electronics,3,10.0,30.0\n"
    )
    return content.encode("utf-8")
