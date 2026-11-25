"""Health endpoint used for uptime / readiness checks."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database.database import engine, get_db
from backend.schemas.common import HealthData

router = APIRouter(prefix="/api/health", tags=["health"])

APP_VERSION = "1.0.0"


@router.get("", response_model=HealthData)
def health_check(db: Session = Depends(get_db)) -> HealthData:
    """Report application and database status."""
    db_status = "connected"
    try:
        db.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        db_status = "error"
    return HealthData(
        status="degraded" if db_status == "error" else "ok",
        app=settings.app_name,
        version=APP_VERSION,
        environment=settings.app_env,
        database=f"sqlite ({db_status})" if str(engine.url).startswith("sqlite") else db_status,
        time=datetime.now(timezone.utc).isoformat(),
    )
