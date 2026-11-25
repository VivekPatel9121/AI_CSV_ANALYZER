"""Pydantic schemas for dataset upload, listing and preview."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class DatasetMeta(BaseModel):
    id: int
    filename: str
    original_filename: str
    file_size: int
    row_count: int
    column_count: int
    encoding: str
    content_hash: str = ""
    is_demo: bool
    analysis_status: str
    upload_timestamp: datetime | None = None


class DatasetUploadResponse(BaseModel):
    success: bool = True
    dataset: DatasetMeta


class DatasetListResponse(BaseModel):
    success: bool = True
    datasets: list[DatasetMeta]


class PreviewRequest(BaseModel):
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=100)


class PreviewRow(BaseModel):
    index: int
    cells: list[Any]


class PreviewResponse(BaseModel):
    success: bool = True
    dataset_id: int
    headers: list[str]
    rows: list[PreviewRow]
    total_rows: int
    offset: int
    limit: int
    has_more: bool


class DeleteResponse(BaseModel):
    success: bool = True
    deleted_id: int
