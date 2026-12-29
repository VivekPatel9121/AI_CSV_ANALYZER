"""Conservative, dataset-independent CSV cleaning rules."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import re
from numbers import Number

MISSING_TOKENS = {"", "na", "n/a", "null", "none", "?", "-"}


def classify_column(column: Any, series: pd.Series) -> str:
    """Infer a useful cleaning role without changing the values."""
    name = str(column).casefold()
    if any(token in name for token in ("id", "number", "code", "key")):
        return "id"
    nonmissing = series.dropna()
    if not len(nonmissing):
        return "categorical"
    if pd.api.types.is_bool_dtype(series.dtype):
        return "boolean"
    if pd.api.types.is_datetime64_any_dtype(series.dtype):
        return "datetime"
    numeric = pd.to_numeric(nonmissing, errors="coerce")
    is_numeric = pd.api.types.is_numeric_dtype(series.dtype) or numeric.notna().all()
    if is_numeric:
        if not pd.api.types.is_numeric_dtype(series.dtype):
            has_leading_zero = nonmissing.astype(str).str.strip().str.fullmatch(r"[+-]?0\d+", na=False).any()
            if has_leading_zero:
                return "categorical"
        ratio = nonmissing.nunique() / len(nonmissing)
        if ratio >= 0.98 and nonmissing.nunique() > 10:
            return "id"
        values = numeric.astype(float)
        if values.mod(1).eq(0).all():
            return "integer"
        return "numeric"
    if nonmissing.astype(str).str.casefold().isin({"true", "false", "yes", "no"}).all():
        return "boolean"
    parsed_dates = pd.to_datetime(nonmissing, errors="coerce", format="mixed")
    if parsed_dates.notna().all():
        return "datetime"
    return "categorical"


def is_identifier(column: Any, series: pd.Series) -> bool:
    return classify_column(column, series) == "id"


def parse_number(value: Any) -> Any:
    """Compatibility helper; automatic cleaning never parses text columns."""
    if pd.isna(value):
        return pd.NA
    text = str(value).strip()
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    text = re.sub(r"[$£€¥,\s]", "", text).replace("%", "")
    return pd.to_numeric(text, errors="coerce")


def quality_score(df: pd.DataFrame) -> float:
    from backend.services.csv_analyzer import assess_quality, compute_statistics, infer_column_types

    types = infer_column_types(df)
    return float(assess_quality(df, types, compute_statistics(df, types))["health_score"])


def _missing_mask(series: pd.Series) -> pd.Series:
    token_mask = series.map(lambda value: isinstance(value, str) and value.strip().casefold() in MISSING_TOKENS)
    return series.isna() | token_mask


def _same_value(left: Any, right: Any) -> bool:
    if pd.isna(left) and pd.isna(right):
        return True
    if isinstance(left, Number) and not isinstance(left, bool) and isinstance(right, Number) and not isinstance(right, bool):
        return float(left) == float(right)
    return type(left) is type(right) and left == right or str(left) == str(right)


def automatic_clean(
    source: pd.DataFrame,
    outlier_treatment: bool = False,
    outlier_strategy: str = "flag",
    output_dir: str | Path | None = None,
) -> tuple[pd.DataFrame, dict]:
    """Fill only originally missing cells, de-duplicate, and audit every change."""
    if outlier_strategy not in {"flag", "cap", "remove", "keep"}:
        raise ValueError("outlier_strategy must be flag, cap, remove or keep")
    if outlier_strategy in {"cap", "remove"} and not outlier_treatment:
        # Explicit legacy actions are treated as opt-in only when the config flag is true.
        outlier_strategy = "flag"
    original = source.copy(deep=True)
    df = source.copy(deep=True)
    missing = pd.DataFrame({c: _missing_mask(source[c]) for c in source.columns}, index=source.index)
    missing_counts = {c: int(missing[c].sum()) for c in source.columns}
    token_count = sum(int((missing[c] & source[c].notna()).sum()) for c in source.columns)
    # Mark standard tokens missing only in the working data; all other strings remain exact.
    for column in df.columns:
        df.loc[missing[column], column] = pd.NA

    original_rows, original_columns = len(df), len(df.columns)
    exact_mask = df.duplicated(keep="first")
    exact_removed = df.loc[exact_mask].copy()
    df = df.loc[~exact_mask].copy()

    # Review conflicting duplicate IDs. Keep the first distinct record for each ID.
    id_columns = [c for c in df.columns if is_identifier(c, df[c])]
    review_parts: list[pd.DataFrame] = []
    id_removed_indices: set[Any] = set()
    for column in id_columns:
        valid = df[column].notna()
        duplicated = valid & df[column].duplicated(keep="first")
        if duplicated.any():
            review_parts.append(df.loc[duplicated].copy())
            id_removed_indices.update(df.index[duplicated].tolist())
    if id_removed_indices:
        df = df.drop(index=list(id_removed_indices))
    id_review = pd.concat(review_parts).loc[lambda x: ~x.index.duplicated(keep="first")] if review_parts else df.iloc[0:0].copy()
    validation_baseline = df.copy(deep=True)

    types = {c: classify_column(c, original[c].mask(missing[c])) for c in original.columns}
    actions: dict[str, str] = {}
    imputed_cells: list[dict] = []
    for column in df.columns:
        kind = types[column]
        # The mask is based on the source; no non-missing source cell is assigned.
        col_mask = missing.loc[df.index, column]
        if not col_mask.any() or kind == "id" or kind == "datetime":
            continue
        present = df.loc[~col_mask, column]
        if present.empty and kind not in {"categorical", "boolean"}:
            continue
        if kind in {"integer", "numeric"}:
            numeric = pd.to_numeric(present, errors="raise")
            low_cardinality = numeric.nunique() <= 10
            if low_cardinality:
                fill = numeric.mode().iloc[0]
                reason = "mode imputation for low-cardinality ordinal numeric column"
            else:
                fill = numeric.median()
                reason = "median imputation of originally missing cell"
            if kind == "integer":
                fill = int(round(float(fill)))
            for index in df.index[col_mask]:
                df.at[index, column] = fill
                imputed_cells.append({"row_index": index, "column": column, "original_value": source.at[index, column], "new_value": fill, "reason": reason})
            if kind == "integer":
                df[column] = pd.to_numeric(df[column], errors="coerce").astype("Int64")
        else:
            if not (pd.api.types.is_object_dtype(df[column].dtype) or pd.api.types.is_string_dtype(df[column].dtype)):
                df[column] = df[column].astype("object")
            mode = present.mode(dropna=True)
            fill = mode.iloc[0] if not mode.empty else "Unknown"
            reason = "mode imputation of originally missing categorical cell"
            for index in df.index[col_mask]:
                df.at[index, column] = fill
                imputed_cells.append({"row_index": index, "column": column, "original_value": source.at[index, column], "new_value": fill, "reason": reason})
        actions[str(column)] = f"Filled {int(col_mask.sum())} originally missing cell(s) with {reason}"

    for column, kind in types.items():
        if column in df.columns and kind == "integer":
            df[column] = pd.to_numeric(df[column], errors="coerce").astype("Int64")

    outlier_details: dict[str, dict] = {}
    for column in df.columns:
        if types[column] not in {"integer", "numeric"}:
            continue
        numeric = pd.to_numeric(df[column], errors="coerce")
        values = numeric.dropna()
        if len(values) < 4:
            continue
        q1, q3 = values.quantile([.25, .75])
        spread = q3 - q1
        low, high = q1 - 1.5 * spread, q3 + 1.5 * spread
        flagged = numeric.notna() & ((numeric < low) | (numeric > high))
        outlier_details[str(column)] = {"count": int(flagged.sum()), "lower_bound": float(low), "upper_bound": float(high), "row_indices": [int(i) if isinstance(i, Number) else str(i) for i in df.index[flagged].tolist()]}
        if outlier_treatment and outlier_strategy == "cap":
            df.loc[flagged, column] = numeric.loc[flagged].clip(lower=low, upper=high)
        elif outlier_treatment and outlier_strategy == "remove":
            df = df.loc[~flagged]

    # Build a complete change report, including rows removed by either duplicate rule.
    report_rows: list[dict] = []
    retained_indices = set(df.index)
    for index in original.index:
        if index not in retained_indices:
            reason = "exact duplicate row removed" if index in exact_removed.index else "conflicting duplicate ID row sent to review"
            report_rows.append({"row_index": index, "column": "", "original_value": "", "new_value": "", "reason": reason})
    for index in df.index:
        for column in original.columns:
            old, new = original.at[index, column], df.at[index, column]
            if not _same_value(old, new):
                report_rows.append({"row_index": index, "column": column, "original_value": old, "new_value": new, "reason": "missing token treated as missing and imputed" if missing.at[index, column] else "configured outlier treatment"})
    changed_nonmissing = sum(1 for row in report_rows if row["column"] and not missing.at[row["row_index"], row["column"]])
    if changed_nonmissing and not outlier_treatment:
        raise ValueError("Validation failed: a non-missing value changed")

    # Validate invariants against original non-missing retained cells.
    if df.columns.tolist() != original.columns.tolist():
        raise ValueError("Validation failed: column names or count changed")
    missing_before_total = sum(missing[column].sum() for column in original.columns)
    missing_after_total = sum(_missing_mask(df[column]).sum() for column in df.columns)
    if missing_after_total > missing_before_total:
        raise ValueError("Validation failed: missing values increased")
    for column in original.columns:
        if original[column].notna().any() and df[column].isna().all():
            raise ValueError(f"Validation failed: column {column!r} became entirely NULL")
        for index in df.index:
            if not missing.at[index, column] and not _same_value(original.at[index, column], df.at[index, column]):
                if not outlier_treatment or outlier_strategy not in {"cap", "remove"}:
                    raise ValueError(f"Validation failed: non-missing value changed in {column!r}")
        kind = types[column]
        if column in df and kind in {"integer", "numeric"}:
            old_values = pd.to_numeric(validation_baseline[column], errors="coerce").dropna()
            new_values = pd.to_numeric(df[column], errors="coerce").dropna()
            if len(old_values) and (old_values.min() != new_values.min() or old_values.max() != new_values.max()):
                raise ValueError(f"Validation failed: numeric range changed in {column!r}")
        if column in df and kind in {"categorical", "boolean"}:
            counts_before = validation_baseline[column].dropna().value_counts()
            counts_after = df[column].dropna().value_counts()
            for value, count in counts_before.items():
                if counts_after.get(value, 0) < count:
                    raise ValueError(f"Validation failed: categorical values changed in {column!r}")
            if any(isinstance(value, str) for value in validation_baseline[column].dropna()):
                if not all(isinstance(value, str) for value in df[column].dropna()):
                    raise ValueError(f"Validation failed: text values changed type in {column!r}")

    for row in report_rows:
        row["row_index"] = int(row["row_index"]) if isinstance(row["row_index"], Number) else str(row["row_index"])
        for field in ("original_value", "new_value"):
            value = row[field]
            if pd.isna(value):
                row[field] = ""
            elif hasattr(value, "item"):
                row[field] = value.item()
            elif not isinstance(value, (str, int, float, bool)):
                row[field] = str(value)

    summary = {
        "rows_before": original_rows, "rows_after": len(df), "original_rows": original_rows, "cleaned_rows": len(df),
        "original_columns": original_columns, "cleaned_columns": len(df.columns),
        "exact_duplicates_removed": int(len(exact_removed)), "duplicate_rows_removed": int(len(exact_removed)),
        "empty_rows_removed": 0, "empty_columns_removed": 0,
        "id_duplicates_sent_to_review": int(len(id_review)), "cells_imputed": len(imputed_cells),
        "non_missing_cells_changed": int(changed_nonmissing), "outliers_flagged": sum(v["count"] for v in outlier_details.values()),
        "potential_outliers_flagged": sum(v["count"] for v in outlier_details.values()),
        "outlier_details": outlier_details, "column_types": {str(k): v for k, v in types.items()},
        "missing_tokens_found": token_count, "missing_values_before": sum(missing_counts.values()),
        "missing_values_after": int(sum(_missing_mask(df[c]).sum() for c in df.columns)),
        "cleaned_missing_values": int(sum(_missing_mask(df[c]).sum() for c in df.columns)),
        "invalid_values_handled": 0, "invalid_dates_blanked": 0,
        "missing_values_filled": len(imputed_cells), "missing_values_handled": len(imputed_cells) + token_count,
        "imputable_columns": [str(c) for c in df.columns if types[c] not in {"id", "datetime"}],
        "cleaning_actions": actions, "cleaning_report": report_rows,
        "missing_by_column": {str(k): v for k, v in missing_counts.items()},
        "outlier_treatment": bool(outlier_treatment),
    }
    if output_dir is not None:
        outdir = Path(output_dir)
        outdir.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(report_rows, columns=["row_index", "column", "original_value", "new_value", "reason"]).to_csv(outdir / "cleaning_report.csv", index=False)
        id_review.to_csv(outdir / "duplicate_id_review.csv", index=False)
    return df, summary


def changed_cells(before: pd.DataFrame, after: pd.DataFrame, limit: int | None = None) -> list[dict]:
    result = []
    for index in before.index:
        for column in before.columns.intersection(after.columns):
            if index not in after.index:
                continue
            old, new = before.at[index, column], after.at[index, column]
            if not _same_value(old, new):
                result.append({"row": index, "column": str(column), "before": "" if pd.isna(old) else str(old), "after": "" if pd.isna(new) else str(new)})
                if limit is not None and len(result) >= limit:
                    return result
    return result
