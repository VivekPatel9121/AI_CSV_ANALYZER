"""Security helpers: filename sanitization, header parsing, rate limiting."""

from __future__ import annotations

import hmac
import ipaddress
import re
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path

from fastapi import Header, HTTPException, Request, status

from backend.config import settings
from backend.utils.logging import get_logger

logger = get_logger("security")

_INVALID_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_filename(filename: str) -> str:
    """Strip path components and dangerous characters from a client filename.

    The result is used only for display/record purposes; the on-disk name is
    always a fresh UUID so uploaded content can never dictate paths.
    """
    name = Path(filename or "upload.csv").name
    name = _INVALID_FILENAME_CHARS.sub("_", name).strip("._")
    if not name:
        name = "upload.csv"
    return name[:255]


def generate_storage_filename(original_filename: str) -> str:
    """Return a safe, unique server-side storage filename."""
    suffix = Path(original_filename).suffix.lower() or ".csv"
    return f"{uuid.uuid4().hex}{suffix}"


def resolve_safe_path(upload_dir: Path, filename: str) -> Path:
    """Resolve a filename inside upload_dir, preventing path traversal."""
    candidate = (upload_dir / filename).resolve()
    base = upload_dir.resolve()
    if base not in candidate.parents and candidate != base:
        raise ValueError("Unsafe upload path")
    return candidate


def verify_app_access_token(token: str | None) -> bool:
    """Compare a browser-provided workspace token without leaking timing data."""
    expected = settings.app_access_token
    return bool(expected and token and hmac.compare_digest(token, expected))


def is_loopback_address(address: str | None) -> bool:
    """Return whether a request originated from a loopback IP address."""
    if not address:
        return False
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def get_api_key_or_raise(api_key: str | None) -> str:
    """Validate presence of the Groq API key header for AI endpoints.

    Falls back to the server-configured GROQ_API_KEY when the client does not
    send a transient X-Groq-API-Key header.
    """
    key = (api_key or "").strip() or settings.groq_api_key
    if not key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "MISSING_API_KEY", "message": "A Groq API key is required for AI requests."},
        )
    return key

# --------------------------------------------------------------------------- #
# Simple in-memory rate limiters
# --------------------------------------------------------------------------- #
class InMemoryRateLimiter:
    """Sliding-window rate limiter keyed by IP address."""

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque] = defaultdict(deque)

    def check(self, key: str) -> bool:
        now = time.monotonic()
        window_start = now - self.window_seconds
        queue = self._hits[key]
        while queue and queue[0] < window_start:
            queue.popleft()
        if len(queue) >= self.max_requests:
            return False
        queue.append(now)
        return True

    def reset(self) -> None:
        self._hits.clear()


rate_limiter = InMemoryRateLimiter(
    settings.rate_limit_max_requests, settings.rate_limit_window_seconds
)
auth_rate_limiter = InMemoryRateLimiter(
    settings.auth_rate_limit_max_requests, settings.rate_limit_window_seconds
)

async def enforce_auth_rate_limit(request: Request) -> None:
    """Limit authentication attempts by client IP and submitted identifier."""
    if not settings.rate_limit_enabled:
        return
    client = request.client.host if request.client else "unknown"
    try:
        payload = await request.json()
    except (ValueError, UnicodeDecodeError):
        payload = {}
    identifier = str(payload.get("identifier", "")).strip().lower() if isinstance(payload, dict) else ""
    key = f"{client}:{identifier}"
    if not auth_rate_limiter.check(key):
        logger.warning("Authentication rate limit exceeded for %s", client)
        raise _rate_limit_error()


async def enforce_rate_limit(request: Request) -> None:
    """FastAPI dependency: apply rate limiting to AI endpoints when enabled."""
    if not settings.rate_limit_enabled:
        return
    client = request.client.host if request.client else "unknown"
    user_id = getattr(request.state, "user_id", None)
    key = f"user:{user_id}" if user_id is not None else f"ip:{client}"
    if not rate_limiter.check(key):
        logger.warning("Rate limit exceeded for %s", client)
        raise _rate_limit_error()


def _rate_limit_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail={
            "code": "RATE_LIMITED",
            "message": "Too many requests. Please slow down and try again shortly.",
        },
    )
