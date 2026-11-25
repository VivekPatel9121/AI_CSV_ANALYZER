from __future__ import annotations

from dotenv import dotenv_values


def _admin_headers(client):
    response = client.post(
        "/api/auth/admin/login",
        json={"identifier": "admin@tests.local", "password": "test-admin-password-123"},
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _user_headers(client):
    response = client.post("/api/auth/register", json={
        "full_name": "AI Config User",
        "username": "ai_config_user",
        "email": "ai_config_user@example.com",
        "password": "secret123",
        "confirm_password": "secret123",
    })
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_ai_key_is_admin_managed_and_persisted(client, monkeypatch, tmp_path):
    from backend.api import analysis

    monkeypatch.setattr(analysis, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(analysis.settings, "groq_api_key", None)
    admin_headers = _admin_headers(client)
    user_headers = _user_headers(client)
    key = "groq-test-key-1234"

    save = client.put("/api/ai/status", json={"api_key": key}, headers=admin_headers)
    assert save.status_code == 200
    assert save.json()["data"] == {"configured": True, "masked_key": "gro...1234"}
    assert dotenv_values(tmp_path / ".env")["GROQ_API_KEY"] == key

    admin_status = client.get("/api/ai/status", headers=admin_headers).json()["data"]
    assert admin_status["configured"] is True
    assert admin_status["masked_key"] == "gro...1234"

    user_status = client.get("/api/ai/status", headers=user_headers).json()["data"]
    assert user_status == {"configured": True}
    assert client.put("/api/ai/status", json={"api_key": key}, headers=user_headers).status_code == 403
    assert client.delete("/api/ai/status", headers=user_headers).status_code == 403
    assert client.post("/api/ai/test", headers=user_headers).status_code == 403

    replacement_key = "groq-replaced-5678"
    replace = client.put("/api/ai/status", json={"api_key": replacement_key}, headers=admin_headers)
    assert replace.status_code == 200
    assert replace.json()["data"]["masked_key"] == "gro...5678"
    assert dotenv_values(tmp_path / ".env")["GROQ_API_KEY"] == replacement_key

    remove = client.delete("/api/ai/status", headers=admin_headers)
    assert remove.status_code == 200
    assert remove.json()["data"] == {"configured": False, "masked_key": None}
    assert dotenv_values(tmp_path / ".env")["GROQ_API_KEY"] == ""
