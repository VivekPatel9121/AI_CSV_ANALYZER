"""AI Data Analyst chat endpoints."""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database import repositories as repo
from backend.database.database import get_db
from backend.schemas.chat import (
    ChatHistoryResponse,
    ChatMessageOut,
    ChatRequest,
    ChatResponse,
    ChatSessionsList,
    ChatSuggestions,
)
from backend.schemas.common import error_detail
from backend.services.ai_context import build_ai_messages, system_instructions
from backend.services.groq_service import GroqClient, GroqError
from backend.utils.logging import get_logger
from backend.utils.security import enforce_rate_limit, get_api_key_or_raise
from backend.utils.auth import ensure_dataset_access

logger = get_logger("api.chat")

router = APIRouter(prefix="/api/chat", tags=["chat"])

FALLBACK_SUGGESTIONS = [
    "What are the key insights in this dataset?",
    "Which column is most important to analyze?",
    "What are the biggest data quality problems?",
    "Summarize the main trends.",
    "Give me 5 recommendations.",
]


def _load_analysis(db: Session, dataset_id: int):
    try:
        dataset = repo.get_dataset(db, dataset_id)
        analysis, _record = repo.load_full_analysis(db, dataset_id)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": str(exc)}) from exc
    return dataset, analysis


@router.get("/suggestions", response_model=ChatSuggestions)
def suggestions(
    dataset_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> ChatSuggestions:
    """Return dataset-aware starter questions for the chat."""
    try:
        dataset, analysis = _load_analysis(db, dataset_id)
    except HTTPException:
        return ChatSuggestions(suggestions=FALLBACK_SUGGESTIONS)
    ensure_dataset_access(dataset, request)

    suggestions_list: list[str] = []
    cols = [c.get("name") for c in analysis.get("columns", [])[:6]]
    if cols:
        suggestions_list.append(f"What are the key insights in this dataset?")
        suggestions_list.append(f"Which columns are most important to analyze? ({', '.join(cols[:3])})")
        suggestions_list.append("What are the biggest data-quality problems?")
    numeric = list(analysis.get("statistics", {}).get("numeric", {}).keys())[:3]
    categorical = list(analysis.get("statistics", {}).get("categorical", {}).keys())[:3]
    if numeric:
        suggestions_list.append(f"Explain the distribution of {numeric[0]}.")
    if numeric and categorical:
        suggestions_list.append(f"Compare {numeric[0]} across {categorical[0]}.")
    suggestions_list.extend(FALLBACK_SUGGESTIONS)
    return ChatSuggestions(suggestions=suggestions_list[:8])


@router.get("/sessions", response_model=ChatSessionsList)
def list_sessions(
    request: Request,
    dataset_id: int | None = None,
    db: Session = Depends(get_db),
) -> ChatSessionsList:
    """List chat sessions, optionally filtered by dataset."""
    user_id = getattr(request.state, "user_id", None)
    sessions = [
        session for session in repo.list_chat_sessions(db, dataset_id=dataset_id)
        if not settings.auth_required or request.state.user_role == "ADMIN" or session.dataset.owner_id == user_id
    ]
    return ChatSessionsList(
        sessions=[
            {
                "id": s.id,
                "dataset_id": s.dataset_id,
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "updated_at": s.updated_at.isoformat() if s.updated_at else None,
            }
            for s in sessions
        ]
    )


@router.post("", response_model=ChatResponse, dependencies=[Depends(enforce_rate_limit)])
def chat(
    body: ChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    x_groq_api_key: str | None = Header(default=None, alias="X-Groq-API-Key"),
) -> ChatResponse:
    """Answer a question about a dataset using the configured Groq model."""
    request_start = time.monotonic()
    api_key = get_api_key_or_raise(x_groq_api_key)
    dataset, analysis = _load_analysis(db, body.dataset_id)
    ensure_dataset_access(dataset, request)

    # Get or create chat session for THIS dataset
    try:
        chat_session = repo.get_or_create_chat_session(db, body.dataset_id, body.session_id)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": str(exc)}) from exc

    # Load recent history for THIS session only
    history_records = repo.list_chat_messages(db, chat_session, limit=settings.chat_history_limit)

    # Convert to simple dicts for context builder
    history_dicts = [{"role": m.role, "content": m.message} for m in history_records]

    # Build AI messages with proper budget management
    messages = build_ai_messages(
        dataset=dataset,
        analysis=analysis,
        user_question=body.message.strip(),
        chat_history=history_dicts,
    )

    client = GroqClient(api_key)
    try:
        reply = client.complete_with_fallback(
            messages,
            temperature=0.3,
            max_tokens=settings.groq_ai_insights_tokens,
        )
    except GroqError as exc:
        latency = int((time.monotonic() - request_start) * 1000)
        logger.warning(
            "Chat failed for dataset %s (hash=%s): %s after %dms",
            body.dataset_id,
            getattr(dataset, "content_hash", "")[:8],
            exc.code,
            latency,
        )
        raise HTTPException(status_code=exc.status_code, detail=error_detail(exc.code, exc.message)) from exc

    repo.add_chat_message(db, chat_session, "user", body.message.strip())
    repo.add_chat_message(db, chat_session, "assistant", reply)
    all_messages = repo.list_chat_messages(db, chat_session, limit=200)

    latency = int((time.monotonic() - request_start) * 1000)
    logger.info(
        "Chat completed for dataset %s: %dms, model=%s",
        body.dataset_id, latency, client.model,
    )

    return ChatResponse(
        session_id=chat_session.id,
        dataset_id=body.dataset_id,
        model=client.model,
        reply=reply,
        messages=[ChatMessageOut(id=m.id, role=m.role, message=m.message, created_at=m.created_at) for m in all_messages],
    )


@router.get("/{session_id}", response_model=ChatHistoryResponse)
def chat_history(
    session_id: int,
    db: Session = Depends(get_db),
) -> ChatHistoryResponse:
    """Return the full message history of a chat session."""
    from backend.database.models import ChatSession

    session = db.get(ChatSession, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=error_detail("NOT_FOUND", "Chat session not found."))
    messages = repo.list_chat_messages(db, session, limit=200)
    return ChatHistoryResponse(
        session_id=session_id,
        messages=[ChatMessageOut(id=m.id, role=m.role, message=m.message, created_at=m.created_at) for m in messages],
    )
