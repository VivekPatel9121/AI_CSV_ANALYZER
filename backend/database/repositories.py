"""Repository layer: data-access helpers over the ORM models."""

from __future__ import annotations

import json
import hashlib
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.database.models import (
    AnalysisResult,
    ChatMessage,
    ChatSession,
    DataCleaningHistory,
    Dataset,
    Report,
    User,
    UserActivity,
    UserSession,
)


class NotFoundError(Exception):
    """Raised when a requested record does not exist."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _json_dumps(data: dict) -> str:
    return json.dumps(data, default=str)


def _json_loads(raw: str, default: dict) -> dict:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


# --------------------------------------------------------------------------- #
# Datasets
# --------------------------------------------------------------------------- #
def create_dataset(
    db: Session,
    *,
    filename: str,
    original_filename: str,
    file_path: str,
    file_size: int,
    content_hash: str = "",
    is_demo: bool = False,
    owner_id: int | None = None,
) -> Dataset:
    dataset = Dataset(
        filename=filename,
        original_filename=original_filename,
        file_path=file_path,
        file_size=file_size,
        content_hash=content_hash,
        is_demo=is_demo,
        owner_id=owner_id,
        analysis_status="pending",
    )
    db.add(dataset)
    db.commit()
    db.refresh(dataset)
    return dataset


def get_dataset(db: Session, dataset_id: int) -> Dataset:
    dataset = db.get(Dataset, dataset_id)
    if dataset is None:
        raise NotFoundError(f"Dataset {dataset_id} not found")
    return dataset


def list_datasets(db: Session, owner_id: int | None = None) -> list[Dataset]:
    query = select(Dataset).order_by(Dataset.created_at.desc())
    if owner_id is not None:
        query = query.where(Dataset.owner_id == owner_id)
    return list(db.scalars(query))


def delete_dataset(db: Session, dataset_id: int) -> None:
    dataset = get_dataset(db, dataset_id)
    db.delete(dataset)
    db.commit()


def set_analysis_status(db: Session, dataset_id: int, status: str) -> None:
    dataset = get_dataset(db, dataset_id)
    dataset.analysis_status = status
    db.commit()


def update_dataset_meta(
    db: Session,
    dataset_id: int,
    *,
    row_count: int,
    column_count: int,
    encoding: str,
) -> None:
    dataset = get_dataset(db, dataset_id)
    dataset.row_count = row_count
    dataset.column_count = column_count
    dataset.encoding = encoding
    dataset.analysis_status = "completed"
    db.commit()


# --------------------------------------------------------------------------- #
# Analysis results
# --------------------------------------------------------------------------- #
def save_analysis(
    db: Session,
    dataset_id: int,
    *,
    summary: str,
    statistics: dict,
    quality: dict,
    insights: dict,
    raw: dict | None = None,
) -> AnalysisResult:
    analysis = AnalysisResult(
        dataset_id=dataset_id,
        summary=summary,
        statistics=_json_dumps(statistics),
        quality=_json_dumps(quality),
        insights=_json_dumps(insights),
        raw=_json_dumps(raw if raw is not None else {}),
    )
    db.add(analysis)
    db.commit()
    db.refresh(analysis)
    return analysis


def get_analysis(db: Session, dataset_id: int) -> AnalysisResult:
    analysis = db.scalar(
        select(AnalysisResult).where(AnalysisResult.dataset_id == dataset_id)
    )
    if analysis is None:
        raise NotFoundError(f"No analysis found for dataset {dataset_id}")
    return analysis


def load_analysis_data(analysis: AnalysisResult) -> tuple[dict, dict, dict]:
    """Return (statistics, quality, insights) as plain dicts."""
    return (
        _json_loads(analysis.statistics, {}),
        _json_loads(analysis.quality, {}),
        _json_loads(analysis.insights, {}),
    )


def load_full_analysis(db: Session, dataset_id: int) -> tuple[dict, AnalysisResult]:
    """Return the full stored analysis payload plus its ORM record."""
    analysis = get_analysis(db, dataset_id)
    return _json_loads(analysis.raw, {}), analysis


# --------------------------------------------------------------------------- #
# Reports
# --------------------------------------------------------------------------- #
def create_report(
    db: Session,
    *,
    dataset_id: int,
    report_format: str,
    filename: str,
    file_path: str,
    status: str = "completed",
) -> Report:
    report = Report(
        dataset_id=dataset_id,
        report_format=report_format,
        filename=filename,
        file_path=file_path,
        status=status,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return report


def get_report(db: Session, report_id: int) -> Report:
    report = db.get(Report, report_id)
    if report is None:
        raise NotFoundError(f"Report {report_id} not found")
    return report


def list_reports(db: Session, dataset_id: int | None = None, limit: int = 20, owner_id: int | None = None) -> list[Report]:
    query = select(Report).join(Dataset, Report.dataset_id == Dataset.id).order_by(Report.created_at.desc())
    if dataset_id is not None:
        query = query.where(Report.dataset_id == dataset_id)
    if owner_id is not None:
        query = query.where(Dataset.owner_id == owner_id)
    return list(db.scalars(query.limit(limit)))


# --------------------------------------------------------------------------- #
# Chat
# --------------------------------------------------------------------------- #
def get_or_create_chat_session(db: Session, dataset_id: int, session_id: int | None) -> ChatSession:
    if session_id is not None:
        session = db.get(ChatSession, session_id)
        if session is None or session.dataset_id != dataset_id:
            raise NotFoundError("Chat session not found")
        return session
    chat_session = ChatSession(dataset_id=dataset_id, updated_at=_now())
    db.add(chat_session)
    db.commit()
    db.refresh(chat_session)
    return chat_session


def add_chat_message(db: Session, chat_session: ChatSession, role: str, message: str) -> ChatMessage:
    record = ChatMessage(chat_session_id=chat_session.id, role=role, message=message)
    chat_session.updated_at = _now()
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def list_chat_messages(db: Session, chat_session: ChatSession, limit: int = 200) -> list[ChatMessage]:
    query = (
        select(ChatMessage)
        .where(ChatMessage.chat_session_id == chat_session.id)
        .order_by(ChatMessage.id.desc())
        .limit(limit)
    )
    return list(reversed(list(db.scalars(query))))


def list_chat_sessions(db: Session, dataset_id: int | None = None) -> list[ChatSession]:
    query = select(ChatSession).order_by(ChatSession.updated_at.desc())
    if dataset_id is not None:
        query = query.where(ChatSession.dataset_id == dataset_id)
    return list(db.scalars(query))


# --------------------------------------------------------------------------- #
# Users and auth
# --------------------------------------------------------------------------- #
def create_user(
    db: Session,
    *,
    full_name: str,
    username: str,
    email: str,
    password_hash: str,
    role: str = "USER",
    status: str = "ACTIVE",
) -> User:
    user = User(
        full_name=full_name,
        username=username,
        email=email,
        password_hash=password_hash,
        role=role,
        status=status,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise
    db.refresh(user)
    return user


def get_user_by_id(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFoundError(f"User {user_id} not found")
    return user


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email.lower().strip()))


def get_user_by_username(db: Session, username: str) -> User | None:
    return db.scalar(select(User).where(User.username == username.strip().lower()))


def list_users(db: Session, *, role: str | None = None, status: str | None = None, search: str = "") -> list[User]:
    query = select(User).where(User.is_guest.is_(False)).order_by(User.created_at.desc())
    if role:
        query = query.where(User.role == role)
    if status:
        query = query.where(User.status == status)
    if search:
        q = f"%{search.lower()}%"
        query = query.where(
            (User.full_name.ilike(q))
            | (User.username.ilike(q))
            | (User.email.ilike(q))
        )
    return list(db.scalars(query))


def update_user(db: Session, user: User, **kwargs) -> User:
    for key, value in kwargs.items():
        if value is not None:
            setattr(user, key, value)
    db.commit()
    db.refresh(user)
    return user


def create_user_session(db: Session, *, user_id: int, token: str, expires_at: datetime | None = None) -> UserSession:
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    session = UserSession(user_id=user_id, token=token_hash, expires_at=expires_at)
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


def get_user_session(db: Session, token: str) -> UserSession | None:
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return db.scalar(select(UserSession).where(UserSession.token == token_hash))


def delete_user_session(db: Session, token: str) -> None:
    session = get_user_session(db, token)
    if session is not None:
        db.delete(session)
        db.commit()


def log_user_activity(db: Session, *, user_id: int, activity_type: str, activity_details: str = "") -> UserActivity:
    activity = UserActivity(user_id=user_id, activity_type=activity_type, activity_details=activity_details)
    db.add(activity)
    db.commit()
    db.refresh(activity)
    return activity


def list_user_activities(db: Session, user_id: int | None = None, limit: int = 20) -> list[UserActivity]:
    query = select(UserActivity).order_by(UserActivity.created_at.desc())
    if user_id is not None:
        query = query.where(UserActivity.user_id == user_id)
    return list(db.scalars(query.limit(limit)))


def create_cleaning_history(
    db: Session,
    *,
    user_id: int,
    original_filename: str,
    cleaned_filename: str | None,
    cleaning_operations: dict,
    original_row_count: int,
    cleaned_row_count: int,
) -> DataCleaningHistory:
    record = DataCleaningHistory(
        user_id=user_id,
        original_filename=original_filename,
        cleaned_filename=cleaned_filename,
        cleaning_operations=json.dumps(cleaning_operations, default=str),
        original_row_count=original_row_count,
        cleaned_row_count=cleaned_row_count,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def list_cleaning_history(db: Session, user_id: int | None = None) -> list[DataCleaningHistory]:
    query = select(DataCleaningHistory).order_by(DataCleaningHistory.created_at.desc())
    if user_id is not None:
        query = query.where(DataCleaningHistory.user_id == user_id)
    return list(db.scalars(query))
