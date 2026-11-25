"""Groq chat-completions client."""

from __future__ import annotations

import time
from typing import Any

import httpx

from backend.config import settings
from backend.utils.logging import get_logger

logger = get_logger("groq_service")


class GroqError(Exception):
    """Typed error raised for any Groq provider failure."""

    def __init__(self, code: str, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _map_error(status_code: int | None, body: Any = None) -> GroqError:
    provider_error = body.get("error") if isinstance(body, dict) else None
    if isinstance(provider_error, dict):
        indicators = " ".join(
            str(provider_error.get(field, "")).lower()
            for field in ("code", "type", "message")
        )
        if any(
            indicator in indicators
            for indicator in ("quota", "billing", "usage limit", "insufficient credit", "hard limit")
        ):
            return GroqError(
                "USAGE_LIMIT",
                "The Groq account has reached a usage or credit limit. Review your Groq Console usage and limits.",
                status_code or 429,
            )
    if status_code == 401:
        return GroqError("INVALID_API_KEY", "The Groq API key could not be authenticated.", 401)
    if status_code == 403:
        return GroqError("FORBIDDEN", "The Groq API key does not have permission for this request.", 403)
    if status_code == 404:
        return GroqError(
            "MODEL_NOT_FOUND",
            "The configured Groq model is unavailable. Check GROQ_MODEL and your Groq model access.",
            404,
        )
    if status_code == 429:
        return GroqError(
            "RATE_LIMITED",
            "Groq rate or usage limits were reached. Wait before retrying or check your Groq Console limits.",
            429,
        )
    if status_code is None:
        return GroqError("AI_TIMEOUT", "The Groq API request timed out. Please try again.", 504)
    if status_code >= 500:
        return GroqError("AI_UNAVAILABLE", "The Groq API is temporarily unavailable. Please try again later.", 503)
    return GroqError(
        "AI_ERROR",
        "Groq rejected the request. Check the configured model and request settings.",
        status_code,
    )


class GroqClient:
    """Thin wrapper around Groq's chat-completions endpoint."""

    def __init__(self, api_key: str, model: str | None = None) -> None:
        self.api_key = api_key
        self.model = model or settings.groq_model

    def _call(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        last_error: GroqError | None = None
        attempts = settings.groq_max_retries + 1

        for attempt in range(1, attempts + 1):
            try:
                with httpx.Client(timeout=settings.groq_timeout_seconds) as client:
                    response = client.post(settings.groq_api_url, json=payload, headers=headers)
            except httpx.TimeoutException:
                last_error = _map_error(None)
            except httpx.HTTPError:
                last_error = GroqError(
                    "AI_UNAVAILABLE",
                    "Could not reach the Groq API. Check your network connection and try again.",
                    503,
                )
            else:
                if response.status_code == 200:
                    try:
                        data = response.json()
                    except ValueError as exc:
                        raise GroqError("AI_ERROR", "Groq returned an unreadable response.", 502) from exc
                    if not isinstance(data, dict):
                        raise GroqError("AI_ERROR", "Groq returned an unexpected response shape.", 502)
                    return data
                try:
                    error_body = response.json()
                except ValueError:
                    error_body = None
                last_error = _map_error(response.status_code, error_body)

            retryable = last_error.code in {"RATE_LIMITED", "AI_UNAVAILABLE", "AI_TIMEOUT"}
            if attempt < attempts and retryable:
                backoff = min(2 ** attempt, 8) + 0.5 * attempt
                logger.warning("Groq request failed (%s); retrying in %.1fs", last_error.code, backoff)
                time.sleep(backoff)
                continue
            break

        raise last_error or GroqError("AI_ERROR", "Unknown Groq API failure.", 502)

    def complete_with_fallback(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int | None = None,
    ) -> str:
        """Try the configured fallback model if the primary model is unavailable."""
        try:
            return self.complete(messages, temperature=temperature, max_tokens=max_tokens)
        except GroqError as exc:
            fallback_model = settings.groq_fallback_model
            if exc.code != "MODEL_NOT_FOUND" or not fallback_model or self.model == fallback_model:
                raise
            logger.warning("Primary Groq model unavailable; trying configured fallback model")
            result = self.complete(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                model=fallback_model,
            )
            self.model = fallback_model
            return result

    def test_connection(self) -> tuple[int, str]:
        """Return (latency_ms, message) for a minimal model request."""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "You are a connectivity test. Reply with exactly: OK"},
                {"role": "user", "content": "ping"},
            ],
            "temperature": 0,
            "max_completion_tokens": 5,
        }
        start = time.monotonic()
        data = self._call(payload)
        elapsed = int((time.monotonic() - start) * 1000)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            content = "OK"
        return elapsed, content.strip() if isinstance(content, str) else "OK"

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        model: str | None = None,
    ) -> str:
        """Send a chat-completions request and return the assistant text."""
        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_completion_tokens"] = max_tokens
        data = self._call(payload)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise GroqError("AI_ERROR", "Groq returned an unexpected response shape.", 502) from exc
        if not isinstance(content, str):
            raise GroqError("AI_ERROR", "Groq returned an unexpected response shape.", 502)
        return content.strip()


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 chars per token) for context budgeting."""
    return max(1, len(text) // 4)


def trim_to_budget(text: str, budget_tokens: int) -> str:
    """Trim text to a rough token budget while keeping the beginning and end."""
    if estimate_tokens(text) <= budget_tokens:
        return text
    keep_chars = budget_tokens * 4
    head = text[: keep_chars // 2]
    tail = text[-keep_chars // 4 :]
    return head + "\n... [context truncated for token budget] ...\n" + tail
