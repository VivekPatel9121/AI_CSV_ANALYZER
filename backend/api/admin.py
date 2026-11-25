"""Admin-only endpoints for user management and dashboard statistics."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.database import repositories as repo
from backend.database.database import get_db
from backend.database.models import DataCleaningHistory, Dataset, User, UserActivity
from backend.utils.auth import create_session_for_user, get_current_user, hash_password, require_admin, verify_password

router = APIRouter(prefix="/api/admin", tags=["admin"])


class AdminLoginRequest(BaseModel):
    identifier: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class AdminUserUpdateRequest(BaseModel):
    full_name: str | None = None
    username: str | None = None
    email: str | None = None
    role: str | None = None
    status: str | None = None


def _serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "full_name": user.full_name,
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "status": user.status,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }


@router.post("/login", response_model=dict)
def admin_login(payload: AdminLoginRequest, db: Session = Depends(get_db)):
    identifier = payload.identifier.strip()
    if "@" in identifier:
        user = repo.get_user_by_email(db, identifier.lower())
    else:
        user = repo.get_user_by_username(db, identifier)
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "INVALID_CREDENTIALS", "message": "Invalid administrator credentials."})
    if user.role != "ADMIN":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "ADMIN_REQUIRED", "message": "This account is not an administrator."})
    if user.status != "ACTIVE":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "USER_DISABLED", "message": "This administrator account is disabled."})
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    repo.log_user_activity(db, user_id=user.id, activity_type="admin_login", activity_details="Administrator logged in")
    token = create_session_for_user(db, user.id)
    return {"success": True, "token": token, "user": _serialize_user(user)}


@router.get("/dashboard", response_model=dict)
def dashboard(request: Request, db: Session = Depends(get_db)):
    require_admin(db, request)
    total_users = db.query(User).filter(User.is_guest.is_(False)).count()
    active_users = db.query(User).filter(User.is_guest.is_(False), User.status == "ACTIVE").count()
    disabled_users = db.query(User).filter(User.is_guest.is_(False), User.status == "DISABLED").count()
    total_datasets = db.query(Dataset).join(User, Dataset.owner_id == User.id).filter(User.is_guest.is_(False)).count()
    total_analyses = db.query(UserActivity).join(User).filter(UserActivity.activity_type == "analysis", User.is_guest.is_(False)).count()
    total_cleaning = db.query(DataCleaningHistory).join(User).filter(DataCleaningHistory.cleaned_filename.is_not(None), User.is_guest.is_(False)).count()
    total_admins = db.query(User).filter(User.is_guest.is_(False), User.role == "ADMIN").count()
    return {
        "success": True,
        "data": {
            "total_users": total_users,
            "total_active_users": active_users,
            "total_disabled_users": disabled_users,
            "total_datasets_uploaded": total_datasets,
            "total_analyses_performed": total_analyses,
            "total_csv_files_cleaned": total_cleaning,
            "total_admin_accounts": total_admins,
        },
    }


@router.get("/users", response_model=dict)
def list_users(
    request: Request,
    db: Session = Depends(get_db),
    role: str | None = None,
    status: str | None = None,
    search: str = "",
):
    require_admin(db, request)
    users = repo.list_users(db, role=role, status=status, search=search)
    active_admins = db.query(User).filter(User.is_guest.is_(False), User.role == "ADMIN", User.status == "ACTIVE").count()
    data = []
    for user in users:
        item = _serialize_user(user)
        item["is_last_active_admin"] = user.role == "ADMIN" and user.status == "ACTIVE" and active_admins <= 1
        item["datasets_uploaded"] = db.query(Dataset).filter(Dataset.owner_id == user.id).count()
        item["analyses_performed"] = db.query(UserActivity).filter(UserActivity.user_id == user.id, UserActivity.activity_type == "analysis").count()
        item["csv_cleaning_operations"] = db.query(DataCleaningHistory).filter(DataCleaningHistory.user_id == user.id, DataCleaningHistory.cleaned_filename.is_not(None)).count()
        data.append(item)
    return {"success": True, "data": data}


@router.get("/users/{user_id}", response_model=dict)
def get_user(user_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(db, request)
    user = repo.get_user_by_id(db, user_id)
    details = _serialize_user(user)
    details["datasets_uploaded"] = db.query(Dataset).filter(Dataset.owner_id == user.id).count()
    details["analyses_performed"] = db.query(UserActivity).filter(UserActivity.user_id == user.id, UserActivity.activity_type == "analysis").count()
    details["csv_cleaning_operations"] = db.query(DataCleaningHistory).filter(DataCleaningHistory.user_id == user.id, DataCleaningHistory.cleaned_filename.is_not(None)).count()
    details["activity"] = [
        {"type": item.activity_type, "details": item.activity_details, "created_at": item.created_at.isoformat() if item.created_at else None}
        for item in repo.list_user_activities(db, user_id=user.id)
    ]
    return {"success": True, "data": details}


@router.patch("/users/{user_id}", response_model=dict)
def update_user(user_id: int, payload: AdminUserUpdateRequest, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(db, request)
    user = repo.get_user_by_id(db, user_id)
    requested_role = payload.role.upper() if payload.role else user.role
    requested_status = payload.status.upper() if payload.status else user.status
    if requested_role not in {"ADMIN", "USER"} or requested_status not in {"ACTIVE", "DISABLED"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "INVALID_USER_STATE", "message": "Role must be ADMIN or USER and status must be ACTIVE or DISABLED."})
    if user.id == actor.id and requested_status != "ACTIVE":
        message = "You cannot disable your own account."
        if user.role == "ADMIN" and user.status == "ACTIVE" and db.query(User).filter(User.is_guest.is_(False), User.role == "ADMIN", User.status == "ACTIVE").count() <= 1:
            message += " The last active administrator cannot be disabled."
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "SELF_DISABLE", "message": message})
    if user.role == "ADMIN" and user.status == "ACTIVE" and (requested_role != "ADMIN" or requested_status != "ACTIVE"):
        if db.query(User).filter(User.is_guest.is_(False), User.role == "ADMIN", User.status == "ACTIVE").count() <= 1:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "LAST_ADMIN", "message": "The last active administrator cannot be disabled or demoted."})
    if payload.full_name is not None:
        full_name = payload.full_name.strip()
        if not full_name or len(full_name) > 100:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "INVALID_NAME", "message": "Name must be between 1 and 100 characters."})
        user.full_name = full_name
    if payload.username is not None:
        username = payload.username.strip().lower()
        if username and repo.get_user_by_username(db, username) and repo.get_user_by_username(db, username).id != user.id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "USERNAME_EXISTS", "message": "This username is already taken."})
        user.username = username
    if payload.email is not None:
        email = str(payload.email).lower().strip()
        if repo.get_user_by_email(db, email) and repo.get_user_by_email(db, email).id != user.id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "EMAIL_EXISTS", "message": "This email address is already registered."})
        user.email = email
    if payload.role is not None:
        user.role = requested_role
    if payload.status is not None:
        user.status = requested_status
    db.commit()
    repo.log_user_activity(db, user_id=actor.id, activity_type="admin_update_user", activity_details=f"Updated user {user.id}")
    return {"success": True, "data": _serialize_user(user)}


@router.post("/users/{user_id}/disable", response_model=dict)
def disable_user(user_id: int, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(db, request)
    user = repo.get_user_by_id(db, user_id)
    if user.id == actor.id:
        message = "You cannot disable your own account."
        if user.role == "ADMIN" and user.status == "ACTIVE" and db.query(User).filter(User.is_guest.is_(False), User.role == "ADMIN", User.status == "ACTIVE").count() <= 1:
            message += " The last active administrator cannot be disabled."
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "SELF_DISABLE", "message": message})
    if user.role == "ADMIN" and user.status == "ACTIVE" and db.query(User).filter(User.is_guest.is_(False), User.role == "ADMIN", User.status == "ACTIVE").count() <= 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "LAST_ADMIN", "message": "The last active administrator cannot be disabled."})
    user.status = "DISABLED"
    db.commit()
    repo.log_user_activity(db, user_id=actor.id, activity_type="account_disabled", activity_details=f"Disabled user {user.id}")
    return {"success": True, "data": _serialize_user(user)}


@router.delete("/users/{user_id}", response_model=dict)
def delete_user(user_id: int, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(db, request)
    user = repo.get_user_by_id(db, user_id)
    if user.role == "ADMIN" and user.status == "ACTIVE" and db.query(User).filter(User.is_guest.is_(False), User.role == "ADMIN", User.status == "ACTIVE").count() <= 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "LAST_ADMIN", "message": "The last active administrator cannot be deleted."})
    db.delete(user)
    db.commit()
    if actor.id != user_id:
        repo.log_user_activity(db, user_id=actor.id, activity_type="admin_delete_user", activity_details=f"Deleted user {user_id}")
    return {"success": True, "data": {"id": user_id}}


@router.post("/users/{user_id}/enable", response_model=dict)
def enable_user(user_id: int, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(db, request)
    user = repo.get_user_by_id(db, user_id)
    user.status = "ACTIVE"
    db.commit()
    repo.log_user_activity(db, user_id=actor.id, activity_type="account_enabled", activity_details=f"Enabled user {user.id}")
    return {"success": True, "data": _serialize_user(user)}
