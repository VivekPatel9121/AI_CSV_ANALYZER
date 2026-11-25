"""Pydantic models for report generation, listing and download responses."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ReportGenerateRequest(BaseModel):
    dataset_id: int
    report_format: str = Field(default="pdf")


class ReportGenerateResponse(BaseModel):
    success: bool = True
    report_id: int
    filename: str
    download_url: str
    report_format: str


class ReportMeta(BaseModel):
    id: int
    dataset_id: int
    report_format: str
    filename: str
    status: str
    created_at: str | None = None
    download_url: str
    extra: dict[str, Any] | None = None


class ReportListResponse(BaseModel):
    success: bool = True
    reports: list[ReportMeta]
