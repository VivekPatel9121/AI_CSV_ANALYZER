"""Upload validation: extension, MIME type, size and content checks."""

from __future__ import annotations

from backend.config import settings
from backend.utils.logging import get_logger

logger = get_logger("file_validation")

ALLOWED_EXTENSIONS = {".csv", ".tsv", ".txt"}
ALLOWED_MIME_TYPES = {
    "text/csv",
    "text/plain",
    "application/csv",
    "application/vnd.ms-excel",
    "application/octet-stream",  # some browsers report this for CSV
}


class ValidationError(Exception):
    """Raised when an uploaded file fails validation."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_upload(
    *,
    original_filename: str,
    content_type: str | None,
    size: int,
) -> None:
    """Validate extension, MIME type (when available) and size."""
    lower_name = (original_filename or "").lower()
    suffix = ""
    if "." in lower_name:
        suffix = "." + lower_name.rsplit(".", 1)[1]

    if not lower_name or suffix not in ALLOWED_EXTENSIONS:
        raise ValidationError(
            "INVALID_FILE_TYPE",
            "Unsupported file type. Please upload a CSV file.",
        )

    if content_type and content_type not in ALLOWED_MIME_TYPES:
        raise ValidationError(
            "INVALID_MIME_TYPE",
            f"File content type '{content_type}' is not supported. Please upload a CSV file.",
        )

    if size <= 0:
        raise ValidationError("EMPTY_FILE", "The uploaded file is empty.")

    if size > settings.max_upload_size_bytes:
        raise ValidationError(
            "FILE_TOO_LARGE",
            f"File is too large. Maximum allowed size is {settings.max_upload_size_mb} MB.",
        )


def validate_demo_row_count(row_count: int) -> None:
    if row_count < 1:
        raise ValidationError("EMPTY_CSV", "The CSV file contains no data rows.")
    if row_count > settings.max_rows:
        raise ValidationError(
            "FILE_TOO_LARGE",
            f"The CSV has more than {settings.max_rows:,} rows, which exceeds the supported limit.",
        )
