"""Unit tests for Groq requests, authentication and provider errors."""

from __future__ import annotations

import httpx
import pytest

from backend.services.groq_service import GroqClient, GroqError


class FakeResponse:
    def __init__(self, status_code, payload) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeClient:
    """httpx.Client stand-in with programmable sequence of responses."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def post(self, url, json, headers):
        self.calls.append((url, json, headers))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _install_fake_client(monkeypatch, module, fake):
    monkeypatch.setattr(module.httpx, "Client", lambda **kwargs: fake)


def test_invalid_api_key_maps_to_safe_error(monkeypatch):
    import backend.services.groq_service as module

    fake = FakeClient([FakeResponse(401, {"error": {"message": "sensitive provider detail"}})])
    _install_fake_client(monkeypatch, module, fake)

    with pytest.raises(GroqError) as excinfo:
        GroqClient("groq-test-key").complete([{"role": "user", "content": "hi"}])

    assert excinfo.value.code == "INVALID_API_KEY"
    assert excinfo.value.status_code == 401
    assert "sensitive provider detail" not in excinfo.value.message
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    ("status_code", "code"),
    [(403, "FORBIDDEN"), (404, "MODEL_NOT_FOUND"), (429, "RATE_LIMITED"), (503, "AI_UNAVAILABLE")],
)
def test_provider_errors_are_mapped_without_raw_details(monkeypatch, status_code, code):
    import backend.services.groq_service as module

    fake = FakeClient([FakeResponse(status_code, {"error": {"message": "private provider detail"}})])
    _install_fake_client(monkeypatch, module, fake)
    monkeypatch.setattr(module.settings, "groq_max_retries", 0)

    with pytest.raises(GroqError) as excinfo:
        GroqClient("groq-test-key").complete([{"role": "user", "content": "hi"}])

    assert excinfo.value.code == code
    assert excinfo.value.status_code == (503 if status_code == 503 else status_code)
    assert "private provider detail" not in excinfo.value.message


def test_insufficient_quota_maps_to_safe_usage_limit_error(monkeypatch):
    import backend.services.groq_service as module

    fake = FakeClient([
        FakeResponse(
            400,
            {"error": {"code": "insufficient_quota", "message": "private billing response"}},
        )
    ])
    _install_fake_client(monkeypatch, module, fake)
    monkeypatch.setattr(module.settings, "groq_max_retries", 0)

    with pytest.raises(GroqError) as excinfo:
        GroqClient("groq-test-key").complete([{"role": "user", "content": "hi"}])

    assert excinfo.value.code == "USAGE_LIMIT"
    assert "private billing response" not in excinfo.value.message


def test_uses_groq_endpoint_bearer_auth_and_chat_payload(monkeypatch):
    import backend.services.groq_service as module

    fake = FakeClient([FakeResponse(200, {"choices": [{"message": {"content": "OK"}}]})])
    _install_fake_client(monkeypatch, module, fake)
    monkeypatch.setattr(module.settings, "groq_api_url", "https://api.groq.com/openai/v1/chat/completions")

    client = GroqClient("groq-test-key", model="openai/gpt-oss-120b")
    result = client.complete([{"role": "user", "content": "hi"}], max_tokens=123)

    url, payload, headers = fake.calls[0]
    assert result == "OK"
    assert url == "https://api.groq.com/openai/v1/chat/completions"
    assert headers["Authorization"] == "Bearer groq-test-key"
    assert payload == {
        "model": "openai/gpt-oss-120b",
        "messages": [{"role": "user", "content": "hi"}],
        "temperature": 0.3,
        "max_completion_tokens": 123,
    }


def test_retries_on_rate_limit_then_succeeds(monkeypatch):
    import backend.services.groq_service as module

    fake = FakeClient([
        FakeResponse(429, {"error": {"message": "rate limited"}}),
        FakeResponse(200, {"choices": [{"message": {"content": "final answer"}}]}),
    ])
    _install_fake_client(monkeypatch, module, fake)
    monkeypatch.setattr(module.settings, "groq_max_retries", 2)
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)

    result = GroqClient("groq-test-key").complete([{"role": "user", "content": "hi"}])

    assert result == "final answer"
    assert len(fake.calls) == 2


def test_primary_model_not_found_uses_configured_fallback(monkeypatch):
    import backend.services.groq_service as module

    fake = FakeClient([
        FakeResponse(404, {"error": {"message": "not found"}}),
        FakeResponse(200, {"choices": [{"message": {"content": "fallback answer"}}]}),
    ])
    _install_fake_client(monkeypatch, module, fake)
    monkeypatch.setattr(module.settings, "groq_max_retries", 0)
    monkeypatch.setattr(module.settings, "groq_fallback_model", "openai/gpt-oss-20b")
    client = GroqClient("groq-test-key", model="openai/gpt-oss-120b")

    assert client.complete_with_fallback([{"role": "user", "content": "hi"}]) == "fallback answer"
    assert [call[1]["model"] for call in fake.calls] == [
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
    ]
    assert client.model == "openai/gpt-oss-20b"


def test_connection_verification_sends_minimal_model_request(monkeypatch):
    import backend.services.groq_service as module

    fake = FakeClient([FakeResponse(200, {"choices": [{"message": {"content": "OK"}}]})])
    _install_fake_client(monkeypatch, module, fake)
    client = GroqClient("groq-test-key", model="openai/gpt-oss-120b")

    latency_ms, response = client.test_connection()

    assert latency_ms >= 0
    assert response == "OK"
    assert fake.calls[0][1]["model"] == "openai/gpt-oss-120b"
    assert fake.calls[0][1]["max_completion_tokens"] == 5


def test_network_error_does_not_expose_exception_details(monkeypatch):
    import backend.services.groq_service as module

    fake = FakeClient([httpx.ConnectError("private connection detail")])
    _install_fake_client(monkeypatch, module, fake)
    monkeypatch.setattr(module.settings, "groq_max_retries", 0)

    with pytest.raises(GroqError) as excinfo:
        GroqClient("groq-test-key").complete([{"role": "user", "content": "hi"}])

    assert excinfo.value.code == "AI_UNAVAILABLE"
    assert "private connection detail" not in excinfo.value.message
