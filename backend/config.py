"""Application configuration loaded from environment variables and .env file."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Load .env from the project root if it exists. Missing .env is fine: the
# application still runs with sensible defaults.
load_dotenv(PROJECT_ROOT / ".env")


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: str | None, default: int) -> int:
    if value is None or not str(value).strip().isdigit():
        return default
    return int(value)


class Settings:
    """Centralized, environment-driven application settings."""

    def __init__(self) -> None:
        self.app_name: str = "AI CSV Analyzer"
        self.app_env: str = os.getenv("APP_ENV", "development")
        self.debug: bool = self.app_env.lower() == "development"
        self.app_access_token: str | None = os.getenv("APP_ACCESS_TOKEN") or None

        # Paths
        self.data_dir: Path = Path(os.getenv("DATA_DIR", str(PROJECT_ROOT / "data")))
        self.upload_dir: Path = Path(os.getenv("UPLOAD_DIR", str(PROJECT_ROOT / "uploads")))
        self.reports_dir: Path = Path(os.getenv("REPORTS_DIR", str(PROJECT_ROOT / "reports")))
        self.frontend_dir: Path = Path(os.getenv("FRONTEND_DIR", str(PROJECT_ROOT / "frontend")))
        self.index_file: Path = Path(os.getenv("INDEX_FILE", str(PROJECT_ROOT / "index.html")))

        # Database
        self.database_url: str = os.getenv(
            "DATABASE_URL", f"sqlite:///{(self.data_dir / 'app.db').as_posix()}"
        )

        # Uploads
        self.max_upload_size_mb: int = _as_int(os.getenv("MAX_UPLOAD_SIZE_MB"), 25)
        self.max_upload_size_bytes: int = self.max_upload_size_mb * 1024 * 1024
        self.max_rows: int = _as_int(os.getenv("MAX_ROWS"), 1_000_000)

        # CORS
        self.cors_origins: list[str] = [
            o.strip()
            for o in os.getenv(
                "CORS_ORIGINS",
                "http://localhost:8000,http://127.0.0.1:8000",
            ).split(",")
            if o.strip()
        ]

        # Logging
        self.log_level: str = os.getenv("LOG_LEVEL", "INFO").upper()
        self.log_file: str | None = os.getenv("LOG_FILE") or None

        # Groq
        self.groq_api_key: str | None = os.getenv("GROQ_API_KEY") or None
        self.groq_api_url: str = os.getenv(
            "GROQ_API_URL", "https://api.groq.com/openai/v1/chat/completions"
        )
        self.groq_model: str = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
        self.groq_fallback_model: str = os.getenv(
            "GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b"
        )
        self.groq_timeout_seconds: int = _as_int(os.getenv("GROQ_TIMEOUT_SECONDS"), 60)
        self.groq_max_retries: int = _as_int(os.getenv("GROQ_MAX_RETRIES"), 2)
        self.groq_max_context_tokens: int = _as_int(os.getenv("GROQ_MAX_CONTEXT_TOKENS"), 9000)
        self.groq_ai_insights_tokens: int = _as_int(os.getenv("GROQ_AI_INSIGHTS_TOKENS"), 1200)

        # Chat
        self.chat_history_limit: int = _as_int(os.getenv("CHAT_HISTORY_LIMIT"), 10)
        self.chat_data_context_budget: int = _as_int(os.getenv("CHAT_DATA_CONTEXT_BUDGET"), 4000)
        self.chat_history_budget: int = _as_int(os.getenv("CHAT_HISTORY_BUDGET"), 2000)
        self.chat_total_budget: int = _as_int(os.getenv("CHAT_TOTAL_BUDGET"), 8000)
        self.chat_max_sample_values: int = _as_int(os.getenv("CHAT_MAX_SAMPLE_VALUES"), 5)

        # Rate limiting (per IP)
        self.rate_limit_enabled: bool = _as_bool(os.getenv("RATE_LIMIT_ENABLED"), True)
        self.rate_limit_max_requests: int = _as_int(os.getenv("RATE_LIMIT_MAX_REQUESTS"), 30)
        self.rate_limit_window_seconds: int = _as_int(
            os.getenv("RATE_LIMIT_WINDOW_SECONDS"), 60
        )
        self.auth_rate_limit_max_requests: int = _as_int(
            os.getenv("AUTH_RATE_LIMIT_MAX_REQUESTS"), 10
        )

        # Auth / admin bootstrap
        self.auth_required: bool = _as_bool(os.getenv("AUTH_REQUIRED"), True)
        self.admin_email: str | None = os.getenv("ADMIN_EMAIL") or os.getenv("DEFAULT_ADMIN_EMAIL")
        self.admin_password: str | None = os.getenv("ADMIN_PASSWORD") or os.getenv("DEFAULT_ADMIN_PASSWORD")

        self._ensure_directories()

    def _ensure_directories(self) -> None:
        """Create data / upload / reports directories on startup if missing."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"


settings = Settings()
