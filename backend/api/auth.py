"""Authentication endpoints for registration, login, and profile access."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.database import repositories as repo
from backend.database.database import get_db
from backend.database.models import User
from backend.utils.auth import create_guest_session, create_session_for_user, get_current_user, hash_password, password_hash_needs_rehash, purge_guest_user, verify_password
from backend.utils.security import enforce_auth_rate_limit

router = APIRouter(prefix="/api/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=1)
    username: str = Field(..., min_length=3)
    email: str
    password: str = Field(..., min_length=8)
    confirm_password: str = Field(..., min_length=8)


class LoginRequest(BaseModel):
    identifier: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class AuthResponse(BaseModel):
    success: bool = True
    token: str
    user: dict


def _serialize_user(user) -> dict:
    return {
        "id": user.id,
        "full_name": user.full_name,
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "status": user.status,
        "is_guest": bool(user.is_guest),
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }


@router.post("/register", response_model=dict, dependencies=[Depends(enforce_auth_rate_limit)])
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    full_name = payload.full_name.strip()
    username = payload.username.strip().lower()
    email = payload.email.lower().strip()
    password = payload.password
    if password != payload.confirm_password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "PASSWORD_MISMATCH", "message": "Passwords do not match."})
    if len(password) < 8:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "WEAK_PASSWORD", "message": "Password must be at least 8 characters long."})
    if len(password) > 128:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "PASSWORD_TOO_LONG", "message": "Password must be at most 128 characters long."})
    if not full_name or not username:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "INVALID_INPUT", "message": "Full name and username are required."})
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,80}", username):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "INVALID_USERNAME", "message": "Username must be 3–80 characters using letters, numbers, dots, underscores or hyphens."})
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "INVALID_EMAIL", "message": "Enter a valid email address."})
    if repo.get_user_by_email(db, email):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "EMAIL_EXISTS", "message": "This email is already registered."})
    if repo.get_user_by_username(db, username):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "USERNAME_EXISTS", "message": "This username is already in use."})

    try:
        user = repo.create_user(
            db,
            full_name=full_name,
            username=username,
            email=email,
            password_hash=hash_password(password),
            role="USER",
            status="ACTIVE",
        )
    except IntegrityError as exc:
        db.rollback()
        if repo.get_user_by_email(db, email):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "EMAIL_EXISTS", "message": "This email is already registered."}) from exc
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "USERNAME_EXISTS", "message": "This username is already in use."}) from exc
    repo.log_user_activity(db, user_id=user.id, activity_type="register", activity_details="User registered")
    token = create_session_for_user(db, user.id)
    return {"success": True, "token": token, "user": _serialize_user(user)}


@router.post("/guest", response_model=dict, dependencies=[Depends(enforce_auth_rate_limit)])
def start_guest_session(db: Session = Depends(get_db)):
    token, guest = create_guest_session(db)
    return {"success": True, "token": token, "user": _serialize_user(guest), "expires_in_seconds": 7200}


@router.post("/login", response_model=dict, dependencies=[Depends(enforce_auth_rate_limit)])
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    identifier = payload.identifier.strip()
    if "@" in identifier:
        user = repo.get_user_by_email(db, identifier.lower())
    else:
        user = repo.get_user_by_username(db, identifier)
    if user is None or user.is_guest or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "INVALID_CREDENTIALS", "message": "Invalid email/username or password."})
    if user.status != "ACTIVE":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "USER_DISABLED", "message": "This account is disabled."})
    if password_hash_needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    token = create_session_for_user(db, user.id)
    repo.log_user_activity(db, user_id=user.id, activity_type="login", activity_details="User logged in")
    return {"success": True, "token": token, "user": _serialize_user(user)}


@router.post("/admin/login", response_model=dict, dependencies=[Depends(enforce_auth_rate_limit)])
def admin_login_alias(payload: LoginRequest, db: Session = Depends(get_db)):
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
    if password_hash_needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    repo.log_user_activity(db, user_id=user.id, activity_type="admin_login", activity_details="Administrator logged in")
    token = create_session_for_user(db, user.id)
    return {"success": True, "token": token, "user": _serialize_user(user)}


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    token = request.headers.get("Authorization", "").replace("Bearer ", "", 1).strip() or request.cookies.get("access_token")
    if token:
        session = repo.get_user_session(db, token)
        user = db.get(User, session.user_id) if session else None
        if user is not None and user.is_guest:
            purge_guest_user(db, user.id)
        else:
            repo.delete_user_session(db, token)
    return {"success": True, "message": "Logged out successfully."}


@router.get("/me", response_model=dict)
def current_user(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(db, request)
    return {"success": True, "user": _serialize_user(user)}


@router.get("/profile", response_model=dict)
def profile(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(db, request)
    if user.is_guest:
        raise HTTPException(status_code=403, detail={"code": "ACCOUNT_REQUIRED", "message": "Create a free account to save your datasets and analysis history."})
    from backend.database.models import DataCleaningHistory, Dataset, UserActivity

    datasets_uploaded = db.query(Dataset).filter(Dataset.owner_id == user.id).count()
    analyses_performed = db.query(UserActivity).filter(UserActivity.user_id == user.id, UserActivity.activity_type == "analysis").count()
    cleaning_operations = db.query(DataCleaningHistory).filter(DataCleaningHistory.user_id == user.id, DataCleaningHistory.cleaned_filename.is_not(None)).count()
    return {
        "success": True,
        "profile": {
            **_serialize_user(user),
            "datasets_uploaded": datasets_uploaded,
            "analyses_performed": analyses_performed,
            "csv_cleaning_operations": cleaning_operations,
        },
    }
