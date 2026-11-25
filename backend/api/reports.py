"""Report generation endpoints: generate, persist, download, list and export.

Routes:
  POST /api/reports/generate       -> create + store a report, return report_id/download_url
  GET  /api/reports/download/{id}  -> download a stored report file
  GET  /api/reports                -> list stored reports (optionally filtered by dataset)
  POST /api/reports                -> legacy direct-stream export (pdf | json | csv)

Reports are only available for datasets whose analysis completed successfully.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database import repositories as repo
from backend.database.database import get_db
from backend.database.models import Dataset
from backend.schemas.common import error_detail
from backend.schemas.report import (
    ReportGenerateRequest,
    ReportGenerateResponse,
    ReportListResponse,
    ReportMeta,
)
from backend.services.report_service import build_csv_summary, build_json, build_pdf
from backend.utils.logging import get_logger
from backend.utils.security import generate_storage_filename, resolve_safe_path, sanitize_filename
from backend.utils.auth import ensure_dataset_access

logger = get_logger("api.reports")

router = APIRouter(prefix="/api/reports", tags=["reports"])

ANALYZED_STATUSES = {"completed", "analyzed"}

FORMAT_MIME = {
    "pdf": "application/pdf",
    "json": "application/json",
    "csv": "text/csv",
}
FORMAT_SUFFIX = {"pdf": ".pdf", "json": ".json", "csv": ".csv"}


def _require_valid_format(report_format: str) -> str:
    report_format = (report_format or "pdf").lower()
    if report_format not in FORMAT_MIME:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_detail("INVALID_FORMAT", "report_format must be one of: pdf, json, csv."),
        )
    return report_format


def _load_dataset(db: Session, dataset_id: int) -> Dataset:
    if dataset_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_detail("INVALID_DATASET", "A valid dataset_id is required."),
        )
    try:
        return repo.get_dataset(db, dataset_id)
    except repo.NotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=error_detail("NOT_FOUND", str(exc)),
        ) from exc


def _require_analyzed(dataset: Dataset) -> None:
    if dataset.analysis_status not in ANALYZED_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_detail(
                "NOT_ANALYZED",
                "This dataset has not been analyzed successfully yet. "
                "Analyze a dataset first to generate a report.",
            ),
        )


def _dataset_meta(dataset: Dataset) -> dict:
    return {
        "id": dataset.id,
        "filename": dataset.filename,
        "original_filename": dataset.original_filename,
        "file_size": dataset.file_size,
        "row_count": dataset.row_count,
        "column_count": dataset.column_count,
        "encoding": dataset.encoding,
        "is_demo": dataset.is_demo,
    }


def _build_report_content(report_format: str, dataset_meta: dict, analysis: dict) -> bytes:
    """Generate report bytes for a stored analysis payload."""
    if report_format == "pdf":
        return build_pdf(dataset_meta, analysis)
    if report_format == "json":
        return build_json(dataset_meta, analysis, ai_analysis=analysis.get("ai_analysis"))
    return build_csv_summary(analysis)


def _report_download_name(dataset: Dataset, report_format: str) -> str:
    base = _safe_base_name(dataset.original_filename)
    return f"AI_CSV_Analysis_Report_{base}{FORMAT_SUFFIX[report_format]}"


def _persist_report(db: Session, dataset: Dataset, report_format: str, content: bytes) -> tuple:
    """Write report bytes to the reports directory and create a DB record."""
    storage_name = generate_storage_filename(f"report{FORMAT_SUFFIX[report_format]}")
    safe_path = resolve_safe_path(settings.reports_dir, storage_name)
    safe_path.write_bytes(content)

    download_name = _report_download_name(dataset, report_format)
    try:
        record = repo.create_report(
            db,
            dataset_id=dataset.id,
            report_format=report_format,
            filename=download_name,
            file_path=str(safe_path),
            status="completed",
        )
    except Exception:  # noqa: BLE001
        safe_path.unlink(missing_ok=True)
        raise
    return record, download_name


# --------------------------------------------------------------------------- #
# Generate + store
# --------------------------------------------------------------------------- #
@router.post("/generate", response_model=ReportGenerateResponse)
def generate_report(
    body: ReportGenerateRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> ReportGenerateResponse:
    """Generate and store a report for an analyzed dataset."""
    report_format = _require_valid_format(body.report_format)
    dataset = _load_dataset(db, body.dataset_id)
    ensure_dataset_access(dataset, request)
    _require_analyzed(dataset)

    try:
        analysis, _record = repo.load_full_analysis(db, dataset.id)
    except repo.NotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=error_detail("NOT_FOUND", str(exc)),
        ) from exc

    try:
        content = _build_report_content(report_format, _dataset_meta(dataset), analysis)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Report generation failed for dataset %s", dataset.id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=error_detail("REPORT_FAILED", "The report could not be generated."),
        ) from exc

    try:
        record, download_name = _persist_report(db, dataset, report_format, content)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Report persistence failed for dataset %s", dataset.id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=error_detail("REPORT_FAILED", "The report could not be saved."),
        ) from exc

    logger.info("Report %s generated for dataset %s (format=%s)", record.id, dataset.id, report_format)
    return ReportGenerateResponse(
        success=True,
        report_id=record.id,
        filename=download_name,
        download_url=f"/api/reports/download/{record.id}",
        report_format=report_format,
    )


# --------------------------------------------------------------------------- #
# Download stored report
# --------------------------------------------------------------------------- #
@router.get("/download/{report_id}")
def download_report(report_id: int, db: Session = Depends(get_db)) -> FileResponse:
    """Return a previously generated report file."""
    if report_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_detail("INVALID_REPORT", "A valid report_id is required."),
        )
    try:
        report = repo.get_report(db, report_id)
    except repo.NotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=error_detail("NOT_FOUND", str(exc)),
        ) from exc

    path = Path(report.file_path)
    if not path.is_file():
        logger.warning("Report %s file missing at %s", report.id, path.name)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=error_detail("REPORT_FILE_MISSING", "The report file is no longer available."),
        )

    logger.info("Downloading report %s (dataset %s)", report.id, report.dataset_id)
    return FileResponse(
        path=path,
        media_type=FORMAT_MIME.get(report.report_format, "application/octet-stream"),
        filename=report.filename,
    )


# --------------------------------------------------------------------------- #
# List stored reports
# --------------------------------------------------------------------------- #
@router.get("", response_model=ReportListResponse)
def list_reports(
    request: Request,
    dataset_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> ReportListResponse:
    """List stored reports (optionally for a single dataset)."""
    owner_id = getattr(request.state, "user_id", None) if settings.auth_required and getattr(request.state, "user_role", None) != "ADMIN" else None
    reports = repo.list_reports(db, dataset_id=dataset_id, owner_id=owner_id)
    return ReportListResponse(
        success=True,
        reports=[
            ReportMeta(
                id=r.id,
                dataset_id=r.dataset_id,
                report_format=r.report_format,
                filename=r.filename,
                status=r.status,
                created_at=r.created_at.isoformat() if r.created_at else None,
                download_url=f"/api/reports/download/{r.id}",
            )
            for r in reports
        ],
    )


# --------------------------------------------------------------------------- #
# Legacy direct-stream export (kept for the quick PDF/JSON/CSV download cards)
# --------------------------------------------------------------------------- #
@router.post("")
def generate_report_stream(
    request: Request,
    dataset_id: int,
    report_format: str = "pdf",
    db: Session = Depends(get_db),
) -> Response:
    """Generate and stream a report (pdf | json | csv) for an analyzed dataset."""
    report_format = _require_valid_format(report_format)
    dataset = _load_dataset(db, dataset_id)
    ensure_dataset_access(dataset, request)
    _require_analyzed(dataset)

    try:
        analysis, _record = repo.load_full_analysis(db, dataset_id)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=404, detail=error_detail("NOT_FOUND", str(exc))) from exc

    try:
        content = _build_report_content(report_format, _dataset_meta(dataset), analysis)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Report generation failed for dataset %s", dataset_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=error_detail("REPORT_FAILED", "The report could not be generated."),
        ) from exc

    base_name = _safe_base_name(dataset.original_filename)
    headers = {
        "Content-Disposition": f"attachment; filename=\"AI_CSV_Analysis_Report_{base_name}{FORMAT_SUFFIX[report_format]}\""
    }
    logger.info("Report streamed for dataset %s (format=%s)", dataset_id, report_format)
    return Response(content=content, media_type=FORMAT_MIME[report_format], headers=headers)


def _safe_base_name(name: str) -> str:
    cleaned = sanitize_filename(name)
    return cleaned.rsplit(".", 1)[0] if "." in cleaned else cleaned
