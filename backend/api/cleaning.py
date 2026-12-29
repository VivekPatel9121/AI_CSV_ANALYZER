"""CSV cleaning utilities and endpoints for missing-value, duplicate and outlier handling."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pandas as pd

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database import repositories as repo
from backend.database.database import get_db
from backend.database.models import DataCleaningHistory, Dataset
from backend.utils.auth import get_current_user
from backend.utils.file_validation import ValidationError, validate_upload
from backend.utils.logging import get_logger
from backend.utils.security import generate_storage_filename, resolve_safe_path, sanitize_filename

logger = get_logger("api.cleaning")
router = APIRouter(prefix="/api/cleaning", tags=["cleaning"])

_CLEANING_UPLOADS: dict[int, Path] = {}


def _read_dataframe(path: str | Path) -> pd.DataFrame:
    path = Path(path)
    from backend.services.csv_analyzer import _detect_delimiter, _detect_encoding

    encoding = _detect_encoding(path)
    with path.open("r", encoding=encoding, errors="replace", newline="") as handle:
        sample = handle.read(64 * 1024)
    delimiter = _detect_delimiter(sample)
    if path.stat().st_size > settings.max_upload_size_bytes:
        raise HTTPException(status_code=400, detail={"code": "FILE_TOO_LARGE", "message": f"File is too large. Maximum allowed size is {settings.max_upload_size_mb} MB."})
    # Preserve lexical cell values (notably leading zeros and exact category spelling).
    # The cleaner performs explicit type inference after it has built the missing mask.
    df = pd.read_csv(path, sep=delimiter, encoding=encoding, keep_default_na=False, dtype=object, on_bad_lines="error")
    if len(df) > settings.max_rows:
        raise HTTPException(status_code=400, detail={"code": "FILE_TOO_LARGE", "message": f"The CSV has more than {settings.max_rows:,} rows, which exceeds the supported limit."})
    return df


def _quality_report(df: pd.DataFrame) -> dict:
    from backend.services.data_cleaner import _missing_mask

    total_rows = int(len(df))
    total_cols = int(len(df.columns))
    missing_masks = {column: _missing_mask(df[column]) for column in df.columns}
    missing_values = int(sum(mask.sum() for mask in missing_masks.values()))
    missing_by_column = {}
    for column in df.columns:
        count = int(missing_masks[column].sum())
        missing_by_column[str(column)] = {
            "total_rows": total_rows,
            "missing_values": count,
            "missing_percentage": round((count / total_rows * 100) if total_rows else 0.0, 2),
            "unique_values": int(df.loc[~missing_masks[column], column].nunique(dropna=True)),
        }
    duplicate_rows = int(df.duplicated().sum())
    columns_with_missing = [str(col) for col in df.columns if missing_masks[col].any()]
    dtypes = {str(k): str(v) for k, v in df.dtypes.items()}
    duplicate_preview = df[df.duplicated(keep=False)].head(10).fillna("").astype(str).to_dict(orient="records")

    inconsistent_values = {}
    invalid_values = {}
    for col in df.select_dtypes(include=["object", "string"]).columns:
        raw = df[col].dropna().astype(str)
        series = raw.str.strip()
        if series.empty:
            continue
        normalized = series.str.casefold()
        has_whitespace = bool(raw.ne(series).any())
        has_case_variants = bool(series.groupby(normalized).nunique().gt(1).any())
        if has_whitespace or has_case_variants:
            inconsistent_values[str(col)] = {
                "unique_values": int(series.nunique()),
                "has_extra_whitespace": has_whitespace,
                "has_case_variants": has_case_variants,
                "sample_values": raw.unique().tolist()[:10],
            }

        # Flag mixed columns that appear numeric or date-like without coercing
        # or discarding their original values. Users can review and replace them.
        numeric = pd.to_numeric(series.replace("", pd.NA), errors="coerce")
        numeric_candidates = series.ne("")
        numeric_count = int(numeric.notna().sum())
        if numeric_count and numeric_count < int(numeric_candidates.sum()):
            invalid = series[numeric.isna() & numeric_candidates]
            if numeric_count >= max(2, int(numeric_candidates.sum() * 0.5)):
                invalid_values[str(col)] = {
                    "type": "numeric",
                    "count": int(len(invalid)),
                    "sample_values": invalid.unique().tolist()[:10],
                    "row_indices": [int(index) for index in invalid.index[:10]],
                }
        elif "date" in str(col).casefold() and series.ne("").any():
            parsed_dates = pd.to_datetime(series, errors="coerce", format="mixed")
            invalid = series[parsed_dates.isna() & series.ne("")]
            if not invalid.empty:
                invalid_values[str(col)] = {
                    "type": "date",
                    "count": int(len(invalid)),
                    "sample_values": invalid.unique().tolist()[:10],
                    "row_indices": [int(index) for index in invalid.index[:10]],
                }

    outliers = {}
    for col in df.columns:
        numeric = pd.to_numeric(df[col], errors="coerce")
        if numeric.notna().sum() < max(4, int(len(df) * 0.5)):
            continue
        values = numeric.dropna()
        if len(values) < 4:
            continue
        q1 = values.quantile(0.25)
        q3 = values.quantile(0.75)
        iqr = q3 - q1
        lower = q1 - 1.5 * iqr
        upper = q3 + 1.5 * iqr
        flagged = values[(values < lower) | (values > upper)]
        if not flagged.empty:
            outliers[str(col)] = {
                "count": int(len(flagged)),
                "lower_bound": round(float(lower), 6),
                "upper_bound": round(float(upper), 6),
                "sample_values": [float(v) for v in flagged.head(10).tolist()],
                "row_indices": [int(v) for v in flagged.index[:10].tolist()],
                "z_score_count": int(((numeric - values.mean()).abs() > 3 * values.std()).sum()) if values.std() else 0,
            }

    return {
        "total_rows": total_rows,
        "total_columns": total_cols,
        "missing_values": missing_values,
        "duplicate_rows": duplicate_rows,
        "columns_with_missing_values": columns_with_missing,
        "data_types": dtypes,
        "possible_inconsistent_values": inconsistent_values,
        "possible_invalid_values": invalid_values,
        "possible_outliers": outliers,
        "missing_by_column": missing_by_column,
        "duplicate_preview": duplicate_preview,
    }


def _safe_csv_path(job_id: int) -> Path:
    return resolve_safe_path(settings.upload_dir, f"cleaning_{job_id}.csv")


def _formula_safe_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    safe = df.copy(deep=True)
    for column in safe.select_dtypes(include=["object", "string"]).columns:
        values = safe[column].astype("string")
        starts_always = values.str.startswith(("=", "@"), na=False)
        starts_plus_minus = values.str.startswith(("+", "-"), na=False)
        number_or_phone = values.str.fullmatch(r"[+-]?[\d\s().-]+", na=False)
        formula = starts_always | (starts_plus_minus & ~number_or_phone)
        safe.loc[formula, column] = "'" + values.loc[formula]
    return safe


def _changed_cells(before: pd.DataFrame, after: pd.DataFrame) -> list[dict]:
    from backend.services.data_cleaner import changed_cells

    return changed_cells(before, after)


def _preview_records(df: pd.DataFrame, limit: int) -> list[dict]:
    preview = df.head(limit).astype(object).where(pd.notna(df.head(limit)), "")
    return preview.astype(str).to_dict(orient="records")


def _job_or_404(job_id: int, user_id: int, db: Session) -> DataCleaningHistory:
    record = db.get(DataCleaningHistory, job_id)
    if record is None or record.user_id != user_id:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Cleaning job not found."})
    return record


def _record_dataset_id(record: DataCleaningHistory) -> int | None:
    try:
        metadata = json.loads(record.cleaning_operations or "{}")
    except (TypeError, ValueError):
        return None
    value = metadata.get("dataset_id") if isinstance(metadata, dict) else None
    return int(value) if value is not None else None


def _source_path(record: DataCleaningHistory, user_id: int, db: Session) -> Path:
    dataset_id = _record_dataset_id(record)
    if dataset_id is not None:
        dataset = db.get(Dataset, dataset_id)
        if dataset is None or dataset.owner_id != user_id:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Dataset not found."})
        path = resolve_safe_path(settings.upload_dir, Path(dataset.file_path).name)
    else:
        path = _CLEANING_UPLOADS.get(record.id, _safe_csv_path(record.id))
    if not path.is_file():
        raise HTTPException(status_code=404, detail={"code": "SOURCE_FILE_MISSING", "message": "The original CSV for this cleaning job is missing."})
    return path


@router.post("/datasets/{dataset_id}")
def start_dataset_cleaning(dataset_id: int, request: Request, db: Session = Depends(get_db)):
    """Create or reuse a cleaning job backed by the user's existing dataset file."""
    user = get_current_user(db, request)
    if user.is_guest:
        raise HTTPException(status_code=401, detail={"code": "AUTH_REQUIRED", "message": "Sign in to clean a private dataset."})
    dataset = db.get(Dataset, dataset_id)
    if dataset is None or dataset.owner_id != user.id:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Dataset not found."})
    source_path = resolve_safe_path(settings.upload_dir, Path(dataset.file_path).name)
    if not source_path.is_file():
        raise HTTPException(status_code=404, detail={"code": "SOURCE_FILE_MISSING", "message": "The uploaded CSV for this dataset is missing."})
    try:
        df = _read_dataframe(source_path)
    except Exception as exc:
        logger.exception("Could not load dataset %s for cleaning", dataset_id)
        raise HTTPException(status_code=400, detail={"code": "INVALID_CSV", "message": "The selected dataset could not be read for cleaning."}) from exc
    record = None
    for candidate in repo.list_cleaning_history(db, user_id=user.id):
        if _record_dataset_id(candidate) == dataset_id:
            record = candidate
            break
    report = _quality_report(df)
    if record is None:
        record = repo.create_cleaning_history(
            db, user_id=user.id, original_filename=dataset.original_filename,
            cleaned_filename=None,
            cleaning_operations={"dataset_id": dataset.id, "operations": {}},
            original_row_count=len(df), cleaned_row_count=len(df),
        )
    cleaned_result = None
    automatic_report = None
    if record.cleaned_filename:
        cleaned_path = resolve_safe_path(settings.upload_dir, record.cleaned_filename)
        if cleaned_path.is_file():
            cleaned_df = _read_dataframe(cleaned_path)
            try:
                saved_metadata = json.loads(record.cleaning_operations or "{}")
                if isinstance(saved_metadata, dict) and saved_metadata.get("automatic"):
                    automatic_report = saved_metadata.get("report")
            except (TypeError, ValueError):
                automatic_report = None
            cleaned_result = {
                "row_count": len(cleaned_df),
                "column_count": len(cleaned_df.columns),
                "quality_report": _quality_report(cleaned_df),
                "preview": cleaned_df.head(20).fillna("").astype(str).to_dict(orient="records"),
                "cleaned_filename": f"{Path(dataset.original_filename).stem}_cleaned.csv",
                "automatic_report": automatic_report,
            }
    return {
        "success": True,
        "data": {
            "job_id": record.id,
            "dataset_id": dataset.id,
            "original_filename": dataset.original_filename,
            "row_count": len(df),
            "column_count": len(df.columns),
            "quality_report": report,
            "preview": df.head(10).fillna("").to_dict(orient="records"),
            "cleaned_result": cleaned_result,
        },
    }


def _apply_operations(source: pd.DataFrame, operations: dict) -> pd.DataFrame:
    if not isinstance(operations, dict):
        raise HTTPException(status_code=400, detail={"code": "INVALID_OPERATIONS", "message": "Cleaning operations must be an object."})
    df = source.copy(deep=True)
    from backend.services.data_cleaner import _missing_mask
    remove_columns = operations.get("remove_columns", [])
    if remove_columns:
        df = df.drop(columns=[column for column in remove_columns if column in df.columns], errors="ignore")

    drop_missing = operations.get("drop_missing")
    if drop_missing:
        selected = drop_missing.get("columns") if isinstance(drop_missing, dict) else None
        if isinstance(drop_missing, dict) and selected == []:
            raise HTTPException(status_code=400, detail={"code": "MISSING_COLUMNS_REQUIRED", "message": "Select at least one column for missing-value removal."})
        columns = [column for column in (selected or df.columns.tolist()) if column in df.columns]
        if columns:
            missing_rows = pd.DataFrame({column: _missing_mask(df[column]) for column in columns}, index=df.index).any(axis=1)
            df = df.loc[~missing_rows]

    fills = operations.get("fill_missing")
    if isinstance(fills, dict):
        fills = [fills]
    for fill in fills or []:
        column, method = fill.get("column"), fill.get("method")
        if not column or column not in df.columns:
            continue
        series = df[column].copy()
        missing = _missing_mask(series)
        numeric = pd.to_numeric(series, errors="coerce")
        if method in {"mean", "median", "zero"}:
            invalid = ~missing & numeric.isna()
            if invalid.any():
                raise HTTPException(status_code=400, detail={"code": "INVALID_NUMERIC_VALUES", "message": f"{int(invalid.sum())} non-missing values in '{column}' are not numeric."})
            valid_numeric = numeric.loc[~missing]
            value = {"mean": valid_numeric.mean(), "median": valid_numeric.median(), "zero": 0}[method]
            if pd.isna(value):
                raise HTTPException(status_code=400, detail={"code": "NO_NUMERIC_VALUES", "message": f"Column '{column}' has no numeric values."})
            if series.dtype == object:
                series = series.astype(object)
            df[column] = series.mask(missing, float(value))
        elif method == "mode":
            mode = series.loc[~missing].mode()
            if not mode.empty:
                df[column] = series.mask(missing, mode.iloc[0])
        elif method == "custom":
            df[column] = series.mask(missing, fill.get("value", ""))
        elif method == "unknown":
            df[column] = series.mask(missing, "Unknown")
        else:
            raise HTTPException(status_code=400, detail={"code": "INVALID_FILL_METHOD", "message": "Choose mean, median, zero, mode, custom or unknown."})

    if operations.get("drop_duplicates"):
        df = df.drop_duplicates()
    text_columns = list(df.select_dtypes(include=["object", "string"]).columns)
    if operations.get("trim_whitespace"):
        for column in text_columns:
            df[column] = df[column].map(lambda value: value.strip() if isinstance(value, str) else value)
    if operations.get("standardize_text"):
        for column in text_columns:
            if any(part in str(column).casefold() for part in ("id", "sku", "email", "code", "url")):
                continue
            df[column] = df[column].map(
                lambda value: value if isinstance(value, str) and ("@" in value or "://" in value)
                else (value.strip().title() if isinstance(value, str) else value)
            )

    for column, mapping in operations.get("replace_values", {}).items():
        if column in df.columns and isinstance(mapping, dict):
            df[column] = df[column].replace(mapping)

    for column, target in operations.get("convert_types", {}).items():
        if column not in df.columns:
            continue
        if target == "numeric":
            converted = pd.to_numeric(df[column], errors="coerce")
        elif target == "date":
            converted = pd.to_datetime(df[column], errors="coerce", format="mixed")
        elif target == "categorical":
            converted = df[column].astype("category")
        elif target == "text":
            converted = df[column].astype("string")
        else:
            raise HTTPException(status_code=400, detail={"code": "INVALID_DATA_TYPE", "message": f"Unsupported type for '{column}'."})
        invalid = df[column].notna() & converted.isna()
        if invalid.any():
            raise HTTPException(status_code=400, detail={"code": "TYPE_CONVERSION_FAILED", "message": f"Cannot convert {int(invalid.sum())} values in '{column}' to {target}; no data was changed."})
        df[column] = converted

    outliers = operations.get("outliers")
    if outliers:
        method, action = outliers.get("method", "iqr"), outliers.get("action", "remove")
        for column in outliers.get("columns", []):
            if column not in df.columns:
                continue
            numeric = pd.to_numeric(df[column], errors="coerce")
            valid = numeric.dropna()
            if len(valid) < 3:
                continue
            if method == "zscore":
                std = valid.std()
                if not std or pd.isna(std):
                    continue
                center = valid.mean()
                lower, upper = center - 3 * std, center + 3 * std
            elif method == "iqr":
                q1, q3 = valid.quantile(0.25), valid.quantile(0.75)
                spread = q3 - q1
                lower, upper = q1 - 1.5 * spread, q3 + 1.5 * spread
            else:
                raise HTTPException(status_code=400, detail={"code": "INVALID_OUTLIER_METHOD", "message": "Method must be iqr or zscore."})
            flagged = (numeric < lower) | (numeric > upper)
            if action == "remove":
                df = df.loc[~flagged.fillna(False)]
            elif action == "cap":
                df[column] = numeric.clip(lower=lower, upper=upper)
            elif action != "keep":
                raise HTTPException(status_code=400, detail={"code": "INVALID_OUTLIER_ACTION", "message": "Action must be keep, remove or cap."})
    return df


def _automatic_clean(source: pd.DataFrame, outlier_strategy: str = "flag", outlier_treatment: bool = False, output_dir: str | Path | None = None) -> tuple[pd.DataFrame, dict]:
    """Apply deterministic cleanup rules to an in-memory copy."""
    from backend.services.data_cleaner import automatic_clean

    return automatic_clean(source, outlier_strategy=outlier_strategy, outlier_treatment=outlier_treatment, output_dir=output_dir)

@router.post("/{job_id}/auto-clean")
async def auto_clean_dataset(job_id: int, request: Request, db: Session = Depends(get_db)):
    """Automatically clean the existing selected dataset and save a separate CSV."""
    user = get_current_user(db, request)
    record = _job_or_404(job_id, user.id, db)
    source_path = _source_path(record, user.id, db)
    source = _read_dataframe(source_path)
    try:
        payload = await request.json()
    except (ValueError, json.JSONDecodeError):
        payload = {}
    outlier_treatment = bool(payload.get("outlier_treatment", False)) if isinstance(payload, dict) else False
    outlier_strategy = payload.get("outlier_strategy", "flag") if isinstance(payload, dict) else "flag"
    if outlier_strategy not in {"flag", "cap", "remove", "keep"}:
        raise HTTPException(status_code=400, detail={"code": "INVALID_OUTLIER_ACTION", "message": "Outlier strategy must be flag, cap, remove or keep."})
    cleaned, report = _automatic_clean(source, outlier_strategy=outlier_strategy, outlier_treatment=outlier_treatment, output_dir=settings.upload_dir)
    cleaned_path = resolve_safe_path(settings.upload_dir, f"cleaned_{job_id}.csv")
    cleaned.to_csv(cleaned_path, index=False, na_rep="")
    record.cleaned_filename = cleaned_path.name
    record.original_row_count = len(source)
    record.cleaned_row_count = len(cleaned)
    metadata = {"dataset_id": _record_dataset_id(record), "automatic": True, "report": report}
    record.cleaning_operations = json.dumps(metadata, default=str)
    db.commit()
    return {"success": True, "data": {
        "job_id": job_id,
        "original_filename": record.original_filename,
        "cleaned_filename": f"{Path(record.original_filename).stem}_cleaned.csv",
        **report,
        "preview": _preview_records(cleaned, 50),
    }}


@router.post("/upload")
def upload_for_cleaning(
    file: UploadFile = File(...),
    request: Request = None,
    db: Session = Depends(get_db),
):
    user = get_current_user(db, request)
    original_name = file.filename or "dataset.csv"
    content = file.file.read(settings.max_upload_size_bytes + 1)
    if Path(original_name).suffix.lower() != ".csv":
        raise HTTPException(status_code=400, detail={"code": "INVALID_FILE_TYPE", "message": "Please upload a .csv file."})
    try:
        validate_upload(original_filename=original_name, content_type=file.content_type, size=len(content))
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.message}) from exc
    if not content:
        raise HTTPException(status_code=400, detail={"code": "EMPTY_FILE", "message": "The uploaded file is empty."})
    safe_original = sanitize_filename(original_name)
    storage_name = generate_storage_filename(original_name)
    path = resolve_safe_path(settings.upload_dir, storage_name)
    path.write_bytes(content)

    try:
        df = _read_dataframe(path)
    except Exception as exc:  # pragma: no cover - parser-level guard
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail={"code": "INVALID_CSV", "message": "The file could not be parsed as a valid CSV."}) from exc

    report = _quality_report(df)
    record = repo.create_cleaning_history(
        db,
        user_id=user.id,
        original_filename=safe_original,
        cleaned_filename=None,
        cleaning_operations={"report": report},
        original_row_count=len(df),
        cleaned_row_count=len(df),
    )
    permanent_path = _safe_csv_path(record.id)
    path.replace(permanent_path)
    _CLEANING_UPLOADS[record.id] = permanent_path
    return {
        "success": True,
        "data": {
            "job_id": record.id,
            "original_filename": safe_original,
            "quality_report": report,
            "preview": df.head(10).fillna("").to_dict(orient="records"),
        },
    }


@router.get("/{job_id}")
def get_cleaning_job(job_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(db, request)
    record = _job_or_404(job_id, user.id, db)
    path = _source_path(record, user.id, db)
    df = _read_dataframe(path)
    report = _quality_report(df)
    return {"success": True, "data": {"job_id": record.id, "original_filename": record.original_filename, "quality_report": report, "preview": df.head(10).fillna("").to_dict(orient="records")}}


@router.post("/{job_id}/preview")
def preview_cleaning(job_id: int, payload: dict, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(db, request)
    record = _job_or_404(job_id, user.id, db)
    path = _source_path(record, user.id, db)
    original = _read_dataframe(path)
    operations = payload.get("operations", payload)
    cleaned = _apply_operations(original, operations)
    before_quality = _quality_report(original)
    after_quality = _quality_report(cleaned)
    shared_columns = original.columns.intersection(cleaned.columns)
    shared_rows = original.index.intersection(cleaned.index)
    modified_cells = int(original.loc[shared_rows, shared_columns].astype(str).ne(cleaned.loc[shared_rows, shared_columns].astype(str)).sum().sum())
    return {
        "success": True,
        "data": {
            "job_id": job_id,
            "before_row_count": len(original),
            "after_row_count": len(cleaned),
            "before_column_count": len(original.columns),
            "after_column_count": len(cleaned.columns),
            "before_missing_values": before_quality["missing_values"],
            "after_missing_values": after_quality["missing_values"],
            "before_duplicate_rows": before_quality["duplicate_rows"],
            "after_duplicate_rows": after_quality["duplicate_rows"],
            "modified_cells": modified_cells,
            "changed_cells": _changed_cells(original, cleaned),
            "removed_rows": max(len(original) - len(cleaned), 0),
            "preview": cleaned.head(20).fillna("").astype(str).to_dict(orient="records"),
        },
    }


@router.post("/{job_id}/apply")
def apply_cleaning(job_id: int, payload: dict, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(db, request)
    record = _job_or_404(job_id, user.id, db)

    path = _source_path(record, user.id, db)
    source = _read_dataframe(path)
    original_rows = len(source)
    operations = payload.get("operations", payload)
    df = _apply_operations(source, operations)

    cleaned_path = resolve_safe_path(settings.upload_dir, f"cleaned_{job_id}.csv")
    df.to_csv(cleaned_path, index=False, na_rep="")
    record.cleaned_filename = cleaned_path.name
    record.cleaned_row_count = len(df)
    record.cleaning_operations = json.dumps({"dataset_id": _record_dataset_id(record), "operations": operations, "before_rows": original_rows, "after_rows": len(df)}, default=str)
    db.commit()
    return {
        "success": True,
        "data": {
            "job_id": record.id,
            "before_row_count": original_rows,
            "after_row_count": len(df),
            "removed_rows": max(original_rows - len(df), 0),
            "before_column_count": len(source.columns),
            "after_column_count": len(df.columns),
            "before_missing_values": int(source.isna().sum().sum()),
            "after_missing_values": int(df.isna().sum().sum()),
            "before_duplicate_rows": int(source.duplicated().sum()),
            "after_duplicate_rows": int(df.duplicated().sum()),
            "modified_cells": int(source.loc[source.index.intersection(df.index), source.columns.intersection(df.columns)].astype(str).ne(df.loc[source.index.intersection(df.index), source.columns.intersection(df.columns)].astype(str)).sum().sum()),
            "preview": df.head(20).fillna("").astype(str).to_dict(orient="records"),
        },
    }


@router.get("/{job_id}/download")
def download_cleaned_csv(job_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(db, request)
    record = _job_or_404(job_id, user.id, db)
    _source_path(record, user.id, db)
    cleaned_path = resolve_safe_path(settings.upload_dir, record.cleaned_filename or f"cleaned_{job_id}.csv")
    if not cleaned_path.exists():
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "The cleaned CSV file is not available yet."})
    source_name = Path(record.original_filename or "dataset.csv").stem
    download_name = f"{sanitize_filename(source_name) or 'dataset'}_cleaned.csv"
    return FileResponse(path=cleaned_path, filename=download_name, media_type="text/csv")


@router.post("/{job_id}/analyze")
def analyze_cleaned_dataset(job_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(db, request)
    record = _job_or_404(job_id, user.id, db)
    _source_path(record, user.id, db)
    cleaned_path = resolve_safe_path(settings.upload_dir, record.cleaned_filename or f"cleaned_{job_id}.csv")
    if not cleaned_path.exists():
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Cleaned CSV not generated yet."})
    from backend.api.datasets import run_analysis_pipeline
    from backend.services.csv_analyzer import CsvAnalysisError

    analyzed_filename = generate_storage_filename(record.original_filename)
    analyzed_path = resolve_safe_path(settings.upload_dir, analyzed_filename)
    shutil.copyfile(cleaned_path, analyzed_path)
    dataset = repo.create_dataset(
        db,
        filename=analyzed_filename,
        original_filename=record.original_filename,
        file_path=str(analyzed_path),
        file_size=analyzed_path.stat().st_size,
        content_hash="",
        is_demo=False,
        owner_id=user.id,
    )
    try:
        analysis = run_analysis_pipeline(db, dataset)
    except CsvAnalysisError as exc:
        repo.delete_dataset(db, dataset.id)
        analyzed_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.message}) from exc
    return {"success": True, "data": {"dataset_id": dataset.id, "analysis_status": dataset.analysis_status, "summary": analysis.get("summary", "")}}
