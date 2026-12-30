"""Dataset management endpoints: upload, demo, listing, preview, delete."""

from __future__ import annotations

from pathlib import Path

import hashlib

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database import repositories as repo
from backend.database.database import get_db
from backend.schemas import dataset as dataset_schemas
from backend.services.csv_analyzer import CsvAnalysisError, load_csv
from backend.utils.file_validation import ValidationError, validate_upload
from backend.utils.auth import get_current_user
from backend.utils.logging import get_logger
from backend.utils.security import generate_storage_filename, resolve_safe_path, sanitize_filename

logger = get_logger("api.datasets")

router = APIRouter(prefix="/api/datasets", tags=["datasets"])

# Simple in-process cache so paginated previews don't re-decode huge files.
_load_cache: dict[str, tuple[float, object]] = {}
_CACHE_SIZE = 4


def _cached_load(path):
    import os

    try:
        mtime = os.path.getmtime(path)
        entry = _load_cache.get(str(path))
        if entry and entry[0] == mtime:
            return entry[1]
        result = load_csv(path)
    except (FileNotFoundError, OSError, CsvAnalysisError) as exc:
        raise HTTPException(status_code=404, detail={"code": "SOURCE_FILE_MISSING", "message": "The dataset source file is missing or unreadable."}) from exc
    if len(_load_cache) >= _CACHE_SIZE:
        _load_cache.clear()
    _load_cache[str(path)] = (mtime, result)
    return result


def _save_upload(db: Session, file: UploadFile, owner_id: int | None = None) -> dict:
    """Validate, persist and record an uploaded CSV file."""
    original_name = file.filename or "upload.csv"
    content_type = file.content_type

    # Size-guarded streaming read.
    size = 0
    chunks: list[bytes] = []
    while True:
        chunk = file.file.read(1024 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > settings.max_upload_size_bytes:
            raise ValidationError(
                "FILE_TOO_LARGE",
                f"File is too large. Maximum allowed size is {settings.max_upload_size_mb} MB.",
            )
        chunks.append(chunk)

    validate_upload(original_filename=original_name, content_type=content_type, size=size)

    content = b"".join(chunks)
    content_hash = hashlib.sha256(content).hexdigest()
    safe_original = sanitize_filename(original_name)
    storage_name = generate_storage_filename(original_name)
    path = resolve_safe_path(settings.upload_dir, storage_name)
    path.write_bytes(content)

    try:
        dataset = repo.create_dataset(
            db,
            filename=storage_name,
            original_filename=safe_original,
            file_path=str(path),
            file_size=size,
            content_hash=content_hash,
            is_demo=False,
            owner_id=owner_id,
        )
    except Exception:
        path.unlink(missing_ok=True)
        raise

    return {"dataset": dataset, "path": path}


@router.post("/upload", response_model=dataset_schemas.DatasetUploadResponse)
def upload_dataset(
    file: UploadFile = File(...),
    request: Request = None,
    db: Session = Depends(get_db),
) -> dataset_schemas.DatasetUploadResponse:
    """Upload a CSV file, store it safely and run the analysis pipeline."""
    try:
        user = None
        try:
            user = get_current_user(db, request)
        except HTTPException:
            if settings.auth_required:
                raise
        if user is not None and user.is_guest:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "AUTH_REQUIRED", "message": "Sign in to upload a private dataset."})
        owner_id = user.id if user is not None else None
        saved = _save_upload(db, file, owner_id=owner_id)
    except ValidationError as exc:
        logger.warning("Upload rejected: %s (%s)", exc.code, file.filename)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": exc.code, "message": exc.message}) from exc
    except OSError as exc:
        logger.error("Upload storage failure: %s", exc)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail={"code": "STORAGE_ERROR", "message": "Failed to store the uploaded file."}) from exc

    dataset = saved["dataset"]
    try:
        run_analysis_pipeline(db, dataset)
    except CsvAnalysisError as exc:
        repo.delete_dataset(db, dataset.id)
        path = saved["path"]
        _load_cache.pop(str(path), None)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.exception("Could not remove rejected upload for dataset %s", dataset.id)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": exc.code, "message": exc.message}) from exc

    logger.info("Dataset %s uploaded and analyzed (%s rows)", dataset.id, dataset.row_count)
    return dataset_schemas.DatasetUploadResponse(
        dataset=_dataset_meta(dataset, db)
    )


def run_analysis_pipeline(db: Session, dataset) -> dict:
    """Analyze a dataset record, store results and update metadata.

    Returns the full analysis payload dict.
    """
    from backend.services.csv_analyzer import analyze_file
    from backend.services.insights import generate_insights

    logger.info("Analyzing dataset %s", dataset.id)
    try:
        analysis = analyze_file(dataset.file_path)
    except CsvAnalysisError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("Analysis failed for dataset %s", dataset.id)
        raise CsvAnalysisError("ANALYSIS_FAILED", "The dataset could not be analyzed due to an unexpected error.") from exc

    # This named, established Diwali sales sample stores Amount in INR.
    # Keep the exception dataset-specific; all other unmarked datasets stay unknown.
    if Path(dataset.original_filename).name.casefold() == "diwali_sales_data.csv":
        metadata = analysis.setdefault("metadata", {})
        currencies = metadata.setdefault("currency_by_column", {})
        for column in metadata.get("monetary_columns", []):
            if column.strip().casefold() == "amount":
                currencies[column] = "INR"

    insights_payload = generate_insights(analysis)
    analysis["insights"] = insights_payload
    analysis["ai_analysis"] = None

    repo.save_analysis(
        db,
        dataset.id,
        summary=insights_payload["summary"],
        statistics=analysis.get("statistics", {}),
        quality=analysis.get("quality", {}),
        insights={"insights": insights_payload["insights"], "summary": insights_payload["summary"]},
        raw=analysis,
    )
    meta = analysis.get("metadata", {})
    repo.update_dataset_meta(
        db, dataset.id,
        row_count=meta.get("row_count", 0),
        column_count=meta.get("column_count", 0),
        encoding=meta.get("encoding", "utf-8"),
    )
    if dataset.owner_id is not None:
        repo.log_user_activity(db, user_id=dataset.owner_id, activity_type="analysis", activity_details=f"Analyzed dataset {dataset.id}")
    return analysis


def _dataset_meta(dataset, db: Session) -> dict:
    return {
        "id": dataset.id,
        "filename": dataset.filename,
        "original_filename": dataset.original_filename,
        "file_size": dataset.file_size,
        "row_count": dataset.row_count,
        "column_count": dataset.column_count,
        "encoding": dataset.encoding,
        "content_hash": getattr(dataset, "content_hash", ""),
        "is_demo": dataset.is_demo,
        "analysis_status": dataset.analysis_status,
        "upload_timestamp": dataset.upload_timestamp.isoformat() if dataset.upload_timestamp else None,
    }


@router.post("/demo", response_model=dataset_schemas.DatasetUploadResponse)
def create_demo(
    request: Request = None,
    db: Session = Depends(get_db),
) -> dataset_schemas.DatasetUploadResponse:
    """Create and analyze a clearly-labeled demo dataset server-side."""
    from backend.services.demo_data import create_demo_analysis

    payload = create_demo_analysis(db)
    if settings.auth_required:
        payload["dataset"].owner_id = get_current_user(db, request).id
        db.commit()
        repo.log_user_activity(db, user_id=payload["dataset"].owner_id, activity_type="analysis", activity_details=f"Analyzed demo dataset {payload['dataset'].id}")
    return dataset_schemas.DatasetUploadResponse(dataset=_dataset_meta(payload["dataset"], db))


@router.get("", response_model=dataset_schemas.DatasetListResponse)
def list_datasets(request: Request, db: Session = Depends(get_db)) -> dataset_schemas.DatasetListResponse:
    """List all datasets (newest first)."""
    owner_id = get_current_user(db, request).id if settings.auth_required else None
    datasets = repo.list_datasets(db, owner_id=owner_id)
    return dataset_schemas.DatasetListResponse(
        datasets=[_dataset_meta(d, db) for d in datasets]
    )


@router.get("/{dataset_id}", response_model=dataset_schemas.DatasetUploadResponse)
def get_dataset(
    dataset_id: int,
    db: Session = Depends(get_db),
) -> dataset_schemas.DatasetUploadResponse:
    """Fetch metadata for a single dataset."""
    try:
        dataset = repo.get_dataset(db, dataset_id)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": str(exc)}) from exc
    return dataset_schemas.DatasetUploadResponse(dataset=_dataset_meta(dataset, db))


@router.get("/{dataset_id}/preview", response_model=dataset_schemas.PreviewResponse)
def preview_dataset(
    dataset_id: int,
    offset: int = 0,
    limit: int = 20,
    db: Session = Depends(get_db),
) -> dataset_schemas.PreviewResponse:
    """Return a paginated preview of the stored CSV."""
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=400, detail={"code": "INVALID_LIMIT", "message": "limit must be between 1 and 100."})
    if offset < 0:
        raise HTTPException(status_code=400, detail={"code": "INVALID_OFFSET", "message": "offset must be non-negative."})
    try:
        dataset = repo.get_dataset(db, dataset_id)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": str(exc)}) from exc

    try:
        load = _cached_load(dataset.file_path)
    except (FileNotFoundError, OSError, CsvAnalysisError) as exc:
        raise HTTPException(status_code=404, detail={"code": "SOURCE_FILE_MISSING", "message": "The dataset source file is missing or unreadable."}) from exc
    df = load.df
    total = len(df)
    end = min(offset + limit, total)
    rows = []
    for idx in range(offset, end):
        rows.append({
            "index": idx,
            "cells": [_to_py(v) for v in df.iloc[idx].tolist()],
        })
    return dataset_schemas.PreviewResponse(
        dataset_id=dataset_id,
        headers=[str(c) for c in df.columns],
        rows=rows,
        total_rows=total,
        offset=offset,
        limit=limit,
        has_more=end < total,
    )


@router.delete("/{dataset_id}", response_model=dataset_schemas.DeleteResponse)
def delete_dataset(
    dataset_id: int,
    db: Session = Depends(get_db),
) -> dataset_schemas.DeleteResponse:
    """Delete a dataset and its stored file."""
    try:
        dataset = repo.get_dataset(db, dataset_id)
        file_path = dataset.file_path
        report_files = [r.file_path for r in repo.list_reports(db, dataset_id=dataset_id)]
        repo.delete_dataset(db, dataset_id)
        if file_path:
            import os
            try:
                os.remove(file_path)
                _load_cache.pop(str(file_path), None)
            except OSError:
                logger.exception("Could not remove upload file for deleted dataset %s", dataset_id)
        for report_path in report_files:
            try:
                os.remove(report_path)
            except OSError:
                logger.exception("Could not remove report file for deleted dataset %s", dataset_id)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": str(exc)}) from exc
    logger.info("Dataset %s deleted", dataset_id)
    return dataset_schemas.DeleteResponse(deleted_id=dataset_id)


def _to_py(value):
    from backend.services.csv_analyzer import _to_python
    return _to_python(value)


