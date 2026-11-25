"""Tests for AI chat endpoints (with mocked Groq client)."""

from __future__ import annotations

from backend.services.groq_service import GroqError

_CSV = (
    "name,age,score\n"
    "Alice,30,90\n"
    "Bob,25,80\n"
    "Carol,35,95\n"
).encode("utf-8")


class FakeGroqClient:
    """Stub Groq client for deterministic tests."""

    model = "fake-model"

    def __init__(self, api_key: str, model: str | None = None) -> None:
        self.api_key = api_key
        self.model = model or "fake-model"

    def _check(self):
        if self.api_key == "bad-key":
            raise GroqError("INVALID_API_KEY", "bad key", 401)
        if self.api_key == "rate-limited":
            raise GroqError("RATE_LIMITED", "slow down", 429)

    def test_connection(self):
        self._check()
        return (42, "OK")

    def complete(self, messages, **kwargs):
        self._check()
        return "Here are the key insights: the average age is 30."

    def complete_with_fallback(self, messages, **kwargs):
        return self.complete(messages, **kwargs)


def _make_dataset(client):
    response = client.post("/api/datasets/upload", files={"file": ("people.csv", _CSV, "text/csv")})
    assert response.status_code == 200
    return response.json()["dataset"]["id"]


def test_chat_requires_api_key(client):
    dataset_id = _make_dataset(client)
    response = client.post("/api/chat", json={"dataset_id": dataset_id, "message": "hello"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "MISSING_API_KEY"


def test_chat_success(client, monkeypatch):
    monkeypatch.setattr("backend.api.chat.GroqClient", FakeGroqClient)
    dataset_id = _make_dataset(client)
    response = client.post(
        "/api/chat",
        json={"dataset_id": dataset_id, "message": "What are the key insights?"},
        headers={"X-Groq-API-Key": "groq-test-key"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert "average age is 30" in body["reply"]
    assert body["session_id"] > 0
    assert len(body["messages"]) == 2
    assert body["messages"][0]["role"] == "user"
    assert body["messages"][1]["role"] == "assistant"


def test_regular_user_chat_and_insights_use_saved_server_key(client, monkeypatch):
    monkeypatch.setattr("backend.api.chat.GroqClient", FakeGroqClient)
    monkeypatch.setattr("backend.api.analysis.GroqClient", FakeGroqClient)
    monkeypatch.setattr("backend.api.chat.settings.groq_api_key", "server-test-key")
    dataset_id = _make_dataset(client)
    login = client.post("/api/auth/register", json={
        "full_name": "AI Feature User",
        "username": "ai_feature_user",
        "email": "ai_feature_user@example.com",
        "password": "secret123",
        "confirm_password": "secret123",
    })
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['token']}"}

    chat = client.post("/api/chat", json={"dataset_id": dataset_id, "message": "hello"}, headers=headers)
    assert chat.status_code == 200
    assert "average age is 30" in chat.json()["reply"]

    insights = client.post("/api/ai/insights", json={"dataset_id": dataset_id}, headers=headers)
    assert insights.status_code == 200
    assert insights.json()["model"] == "fake-model"


def test_chat_returns_error_for_invalid_key(client, monkeypatch):
    monkeypatch.setattr("backend.api.chat.GroqClient", FakeGroqClient)
    dataset_id = _make_dataset(client)
    response = client.post(
        "/api/chat",
        json={"dataset_id": dataset_id, "message": "hello"},
        headers={"X-Groq-API-Key": "bad-key"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_API_KEY"


def test_chat_rate_limit_error(client, monkeypatch):
    monkeypatch.setattr("backend.api.chat.GroqClient", FakeGroqClient)
    dataset_id = _make_dataset(client)
    response = client.post(
        "/api/chat",
        json={"dataset_id": dataset_id, "message": "hello"},
        headers={"X-Groq-API-Key": "rate-limited"},
    )
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "RATE_LIMITED"


def test_chat_history_and_followups(client, monkeypatch):
    monkeypatch.setattr("backend.api.chat.GroqClient", FakeGroqClient)
    dataset_id = _make_dataset(client)
    first = client.post(
        "/api/chat",
        json={"dataset_id": dataset_id, "message": "first question"},
        headers={"X-Groq-API-Key": "groq-test-key"},
    )
    session_id = first.json()["session_id"]
    second = client.post(
        "/api/chat",
        json={"dataset_id": dataset_id, "message": "follow-up", "session_id": session_id},
        headers={"X-Groq-API-Key": "groq-test-key"},
    )
    assert second.json()["session_id"] == session_id
    assert len(second.json()["messages"]) == 4

    history = client.get(f"/api/chat/{session_id}")
    assert history.status_code == 200
    assert len(history.json()["messages"]) == 4


def test_chat_with_wrong_session_id_returns_404(client, monkeypatch):
    monkeypatch.setattr("backend.api.chat.GroqClient", FakeGroqClient)
    dataset_id = _make_dataset(client)
    response = client.post(
        "/api/chat",
        json={"dataset_id": dataset_id, "message": "hello", "session_id": 999999},
        headers={"X-Groq-API-Key": "groq-test-key"},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_ai_insights_require_key(client):
    dataset_id = _make_dataset(client)
    response = client.post("/api/ai/insights", json={"dataset_id": dataset_id})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "MISSING_API_KEY"


def test_ai_insights_success(client, monkeypatch):
    monkeypatch.setattr("backend.api.analysis.GroqClient", FakeGroqClient)
    dataset_id = _make_dataset(client)
    response = client.post(
        "/api/ai/insights",
        json={"dataset_id": dataset_id},
        headers={"X-Groq-API-Key": "groq-test-key"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["model"] == "fake-model"
    assert len(body["content"]) > 0


def test_ai_test_connection(client, monkeypatch):
    monkeypatch.setattr("backend.api.analysis.GroqClient", FakeGroqClient)
    login = client.post(
        "/api/auth/admin/login",
        json={"identifier": "admin@tests.local", "password": "test-admin-password-123"},
    )
    assert login.status_code == 200
    response = client.post(
        "/api/ai/test",
        headers={"Authorization": f"Bearer {login.json()['token']}", "X-Groq-API-Key": "groq-test-key"},
    )
    assert response.status_code == 200
    assert response.json()["latency_ms"] == 42
