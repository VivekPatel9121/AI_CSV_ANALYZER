"""Database engine, session factory and initialization helpers (SQLAlchemy ORM)."""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import settings
from backend.utils.logging import get_logger

logger = get_logger("database")

DATABASE_URL = settings.database_url
IS_SQLITE = DATABASE_URL.startswith("sqlite")


def _make_engine():
    connect_args = {"check_same_thread": False} if IS_SQLITE else {}
    engine = create_engine(
        DATABASE_URL,
        connect_args=connect_args,
        pool_pre_ping=True,
        future=True,
    )
    if IS_SQLITE:
        # Enforce foreign keys and WAL journal mode for reliability.
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):  # noqa: ANN001
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


engine = _make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def init_db(*, setup_admin: bool = True) -> None:
    """Create all tables if they do not exist yet (SQLite auto-initialization)."""
    from backend.database import models  # noqa: F401  (register models)
    from backend.utils.auth import ensure_default_admin, purge_expired_guest_users
    from sqlalchemy.orm import Session

    Base.metadata.create_all(bind=engine)
    # Ensure content_hash column exists on datasets table (migration for existing DBs).
    if IS_SQLITE:
        with engine.connect() as conn:
            try:
                result = conn.execute(text("PRAGMA table_info(datasets)"))
                columns = [row[1] for row in result.fetchall()]
                if "content_hash" not in columns:
                    conn.execute(text("ALTER TABLE datasets ADD COLUMN content_hash VARCHAR(64) DEFAULT ''"))
                    conn.commit()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not ensure content_hash column: %s", exc)
            try:
                columns = [row[1] for row in conn.execute(text("PRAGMA table_info(datasets)")).fetchall()]
                if "owner_id" not in columns:
                    conn.execute(text("ALTER TABLE datasets ADD COLUMN owner_id INTEGER REFERENCES users(id) ON DELETE SET NULL"))
                    conn.commit()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not ensure dataset owner column: %s", exc)
            try:
                columns = [row[1] for row in conn.execute(text("PRAGMA table_info(users)")).fetchall()]
                if "is_guest" not in columns:
                    conn.execute(text("ALTER TABLE users ADD COLUMN is_guest BOOLEAN NOT NULL DEFAULT 0"))
                    conn.commit()
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_is_guest ON users (is_guest)"))
                conn.commit()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not ensure guest account column: %s", exc)
    with SessionLocal() as session:
        if setup_admin:
            ensure_default_admin(session)
        purge_expired_guest_users(session)
    logger.info("Database initialized at %s", DATABASE_URL)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency that yields a database session."""
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()
