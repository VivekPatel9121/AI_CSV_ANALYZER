from __future__ import annotations


def test_admin_login_rate_limit(client, monkeypatch):
    from backend.utils.security import auth_rate_limiter
    from backend.config import settings

    auth_rate_limiter.reset()
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(auth_rate_limiter, "max_requests", 1)
    payload = {"identifier": "admin@tests.local", "password": "wrong-password"}

    assert client.post("/api/auth/admin/login", json=payload).status_code == 401
    limited = client.post("/api/auth/admin/login", json=payload)
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "RATE_LIMITED"
    auth_rate_limiter.reset()


def test_guest_session_rate_limit(client, monkeypatch):
    from backend.utils.security import auth_rate_limiter
    from backend.config import settings

    auth_rate_limiter.reset()
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(auth_rate_limiter, "max_requests", 1)

    assert client.post("/api/auth/guest").status_code == 200
    limited = client.post("/api/auth/guest")
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "RATE_LIMITED"
    auth_rate_limiter.reset()
