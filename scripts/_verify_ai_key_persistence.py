"""Disposable backend check against a copied SQLite database."""

import asyncio
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from starlette.requests import Request
from fastapi import HTTPException
from dotenv import load_dotenv

import backend.api.analysis as analysis
import backend.config as config
from backend.config import settings
from backend.database.database import SessionLocal
from backend.database.models import User
from backend.database.repositories import create_user_session
from backend.utils.security import get_api_key_or_raise


def request_for(token=None, body=None):
    headers = [(b"content-type", b"application/json")]
    if token:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    raw = json.dumps(body or {}).encode()
    async def receive():
        return {"type": "http.request", "body": raw, "more_body": False}
    return Request({"type": "http", "method": "PUT", "path": "/api/ai/status",
                    "headers": headers, "query_string": b"", "server": ("test", 80),
                    "client": ("127.0.0.1", 1), "scheme": "http"}, receive)


with tempfile.TemporaryDirectory() as temp:
    env_root = Path(temp)
    analysis.PROJECT_ROOT = env_root
    config.PROJECT_ROOT = env_root
    with SessionLocal() as db:
        admin = db.query(User).filter(User.role == "ADMIN", User.is_guest.is_(False)).first()
        regular = db.query(User).filter(User.role == "USER", User.is_guest.is_(False)).first()
        assert admin and regular
        expiry = datetime.now(timezone.utc) + timedelta(hours=1)
        admin_token = "test-admin-token"
        regular_token = "test-user-token"
        create_user_session(db, user_id=admin.id, token=admin_token, expires_at=expiry)
        create_user_session(db, user_id=regular.id, token=regular_token, expires_at=expiry)

        try:
            asyncio.run(analysis.save_ai_key(request_for(regular_token, {"api_key": "gsk-denied-test-123456"}), db))
            raise RuntimeError("regular account unexpectedly saved an AI key")
        except HTTPException as exc:
            if exc.status_code != 403:
                raise RuntimeError("regular account did not receive an authorization denial") from None
        if (env_root / ".env").exists():
            raise RuntimeError("regular account created a key file")

        first_key = "gsk-test-first-1234567890"
        saved = asyncio.run(analysis.save_ai_key(request_for(admin_token, {"api_key": first_key}), db))
        if saved["data"].get("masked_key") != "gsk...7890" or first_key in repr(saved):
            raise RuntimeError("save response was not safely masked")
        if get_api_key_or_raise(None) != first_key:
            raise RuntimeError("server did not use saved key as its default")
        os.environ.pop("GROQ_API_KEY", None)
        load_dotenv(env_root / ".env", override=False)
        if config.Settings().groq_api_key != first_key:
            raise RuntimeError("saved key did not reload from .env")

        second_key = "gsk-test-replaced-abcdefgh"
        replaced = asyncio.run(analysis.save_ai_key(request_for(admin_token, {"api_key": second_key}), db))
        if replaced["data"].get("masked_key") != "gsk...efgh" or second_key in repr(replaced):
            raise RuntimeError("replace response was not safely masked")
        regular_status = analysis.ai_status(request_for(regular_token), db)
        if set(regular_status["data"]) != {"configured"}:
            raise RuntimeError("regular status response contains setup details")
        admin_status = analysis.ai_status(request_for(admin_token), db)
        if admin_status["data"].get("masked_key") != "gsk...efgh" or second_key in repr(admin_status):
            raise RuntimeError("admin status response was not safely masked")

        removed = analysis.remove_ai_key(request_for(admin_token), db)
        os.environ.pop("GROQ_API_KEY", None)
        load_dotenv(env_root / ".env", override=False)
        if removed["data"].get("configured") or config.Settings().groq_api_key is not None:
            raise RuntimeError("key removal did not persist")
        try:
            get_api_key_or_raise(None)
            raise RuntimeError("removed key remains active in the server")
        except HTTPException as exc:
            if exc.status_code != 400:
                raise RuntimeError("removed key returned an unexpected error") from None
        print("PASS: admin save, replace, remove, masked responses, status privacy, and .env reload.")
        print("PASS: regular account was denied key-save access and received no setup details.")
