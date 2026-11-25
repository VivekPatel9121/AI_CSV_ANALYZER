"""Authentication helpers for secure user sessions."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, status
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database import repositories as repo
from backend.database.models import User
from backend.utils.logging import get_logger

logger = get_logger("auth")


def hash_password(password: str) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a random per-user salt."""
    salt = secrets.token_hex(16)
    iterations = 600_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${digest.hex()}"


def verify_password(password: str, password_hash: str) -> bool:
    """Validate a password against a stored PBKDF2 hash."""
    try:
        if password_hash.startswith("pbkdf2_sha256$"):
            algorithm, iterations_text, salt, digest_hex = password_hash.split("$", 3)
            if algorithm != "pbkdf2_sha256":
                return False
            iterations = int(iterations_text)
        else:
            salt, digest_hex = password_hash.split(":", 1)
            iterations = 100_000
    except (ValueError, TypeError):
        return False
    if iterations < 1:
        return False
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return hmac_compare_digest(derived.hex(), digest_hex)


def password_hash_needs_rehash(password_hash: str) -> bool:
    return not password_hash.startswith("pbkdf2_sha256$600000$")


def hmac_compare_digest(left: str, right: str) -> bool:
    """Constant-time comparison for hashed values."""
    import hmac

    return hmac.compare_digest(left, right)


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def parse_auth_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization") or request.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header.split(" ", 1)[1].strip()
    token = request.cookies.get("access_token") or request.cookies.get("accessToken")
    if token:
        return token
    return request.headers.get("X-Auth-Token") or request.headers.get("x-auth-token")


def _ensure_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def get_current_user(db: Session, request: Request):
    token = parse_auth_token(request)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "AUTH_REQUIRED", "message": "Authentication is required."})
    session = repo.get_user_session(db, token)
    if session is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "INVALID_TOKEN", "message": "Your session is invalid or expired."})
    expires_at = _ensure_aware(session.expires_at)
    if expires_at and expires_at <= datetime.now(timezone.utc):
        user = db.get(User, session.user_id)
        if user is not None and user.is_guest:
            purge_guest_user(db, user.id)
        else:
            repo.delete_user_session(db, token)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "TOKEN_EXPIRED", "message": "Your session has expired."})
    user = repo.get_user_by_id(db, session.user_id)
    if user.status != "ACTIVE":
        repo.delete_user_session(db, token)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "USER_DISABLED", "message": "This account is disabled."})
    return user


def require_admin(db: Session, request: Request):
    user = get_current_user(db, request)
    if user.role != "ADMIN":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "ADMIN_REQUIRED", "message": "Administrator access is required."})
    return user


def ensure_dataset_access(dataset, request: Request) -> None:
    if not settings.auth_required:
        return
    user_id = getattr(request.state, "user_id", None)
    role = getattr(request.state, "user_role", None)
    if user_id is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "AUTH_REQUIRED", "message": "Authentication is required."})
    if role != "ADMIN" and dataset.owner_id != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "NOT_FOUND", "message": "Dataset not found."})


def create_session_for_user(db: Session, user_id: int) -> str:
    token = generate_token()
    expires_at = datetime.now(timezone.utc) + timedelta(days=7)
    repo.create_user_session(db, user_id=user_id, token=token, expires_at=expires_at)
    return token


def create_guest_session(db: Session) -> tuple[str, User]:
    """Create a short-lived, isolated guest identity using existing ownership checks."""
    from backend.database.models import User as UserModel

    guest_name = f"guest_{secrets.token_hex(16)}"
    guest_id = -(secrets.randbits(62) + 1)
    while db.get(UserModel, guest_id) is not None:
        guest_id = -(secrets.randbits(62) + 1)
    guest = UserModel(
        id=guest_id,
        full_name="Guest",
        username=guest_name,
        email=f"{guest_name}@guest.invalid",
        password_hash=hash_password(generate_token()),
        role="GUEST",
        status="ACTIVE",
        is_guest=True,
    )
    db.add(guest)
    db.commit()
    token = generate_token()
    expires_at = datetime.now(timezone.utc) + timedelta(hours=2)
    repo.create_user_session(db, user_id=guest.id, token=token, expires_at=expires_at)
    return token, guest


def purge_guest_user(db: Session, user_id: int) -> None:
    """Delete only an ephemeral guest's database rows and stored files."""
    guest = db.get(User, user_id)
    if guest is None or not guest.is_guest:
        return
    purge_user_data(db, user_id, delete_user=True)


def purge_user_data(db: Session, user_id: int, *, delete_user: bool = False) -> None:
    """Delete a user's dataset and cleaning rows and their stored files."""
    from pathlib import Path

    from backend.database.models import DataCleaningHistory, Dataset, UserSession
    from backend.utils.security import resolve_safe_path

    user = db.get(User, user_id)
    if user is None:
        return

    upload_names: list[str] = []
    report_names: list[str] = []
    datasets = db.query(Dataset).filter(Dataset.owner_id == user.id).all()
    for dataset in datasets:
        upload_names.append(Path(dataset.file_path).name)
        report_names.extend(Path(report.file_path).name for report in dataset.reports)
        db.delete(dataset)

    cleaning_rows = db.query(DataCleaningHistory).filter(DataCleaningHistory.user_id == user.id).all()
    for cleaning in cleaning_rows:
        upload_names.append(f"cleaning_{cleaning.id}.csv")
        if cleaning.cleaned_filename:
            upload_names.append(Path(cleaning.cleaned_filename).name)
        db.delete(cleaning)

    db.query(UserSession).filter(UserSession.user_id == user.id).delete(synchronize_session=False)
    if delete_user:
        db.delete(user)
    db.commit()

    for name in upload_names:
        try:
            resolve_safe_path(settings.upload_dir, name).unlink(missing_ok=True)
        except (OSError, ValueError):
            logger.warning("Could not remove a temporary guest upload file")
    for name in report_names:
        try:
            resolve_safe_path(settings.reports_dir, name).unlink(missing_ok=True)
        except (OSError, ValueError):
            logger.warning("Could not remove a temporary guest report file")


def purge_expired_guest_users(db: Session) -> None:
    from backend.database.models import UserSession

    now = datetime.now(timezone.utc)
    for guest in db.query(User).filter(User.is_guest.is_(True)).all():
        sessions = db.query(UserSession).filter(UserSession.user_id == guest.id).all()
        if not sessions or all(
            _ensure_aware(session.expires_at) is None or _ensure_aware(session.expires_at) <= now
            for session in sessions
        ):
            purge_guest_user(db, guest.id)


def ensure_default_admin(db: Session) -> None:
    """Create an initial admin only when both credentials are configured."""
    email = (settings.admin_email or "").strip().lower()
    password = settings.admin_password or ""
    if not email or not password:
        return
    if len(password) < 12:
        raise ValueError("ADMIN_PASSWORD must be at least 12 characters.")
    existing = repo.get_user_by_email(db, email)
    if existing is not None:
        if existing.role == "ADMIN":
            return
        raise ValueError("ADMIN_EMAIL belongs to a non-admin account; choose a different initial administrator email.")
    username = email.split("@", 1)[0][:70] or "admin"
    if repo.get_user_by_username(db, username):
        username = f"{username}_{secrets.token_hex(4)}"
    repo.create_user(
        db,
        full_name="System Administrator",
        username=username,
        email=email,
        password_hash=hash_password(password),
        role="ADMIN",
        status="ACTIVE",
    )
