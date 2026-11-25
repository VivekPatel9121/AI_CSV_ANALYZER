"""Shared Pydantic response envelopes."""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    success: bool = False
    error: ErrorDetail


class SuccessResponse(BaseModel):
    success: bool = True


class GenericResponse(BaseModel, Generic[T]):
    success: bool = True
    data: T


class HealthData(BaseModel):
    status: str
    app: str
    version: str
    environment: str
    database: str
    time: str


def ok(data: Any) -> GenericResponse[Any]:
    """Build a generic success envelope."""
    return GenericResponse[Any](success=True, data=data)


def error_detail(code: str, message: str) -> dict[str, str]:
    """Build the standard error detail payload for HTTPException handlers."""
    return {"code": code, "message": message}
