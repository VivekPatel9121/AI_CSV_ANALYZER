"""Pydantic schemas for the AI chat feature."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ChatMessageOut(BaseModel):
    id: int
    role: str
    message: str
    created_at: datetime | None = None


class ChatRequest(BaseModel):
    dataset_id: int
    message: str = Field(..., min_length=1, max_length=4000)
    session_id: int | None = None


class ChatResponse(BaseModel):
    success: bool = True
    session_id: int
    dataset_id: int
    model: str
    reply: str
    messages: list[ChatMessageOut]


class ChatHistoryResponse(BaseModel):
    success: bool = True
    session_id: int
    messages: list[ChatMessageOut]


class ChatSessionsList(BaseModel):
    success: bool = True
    sessions: list[dict[str, Any]]  # type: ignore[name-defined]


class ChatSuggestions(BaseModel):
    success: bool = True
    suggestions: list[str]
