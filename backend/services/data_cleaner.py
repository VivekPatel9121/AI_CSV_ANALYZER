"""Pure pandas cleaning rules used by the cleaning API."""

from __future__ import annotations

import re
from typing import Any

import pandas as pd

PLACEHOLDERS = {"?", "-", "--", "n/a", "na", "nan", "null", "none", "missing", "unknown", "#n/a"}
NUMERIC_HINTS = ("amount", "price", "score", "quantity", "count", "total", "age", "salary", "revenue", "value", "number", "rate", "percent", "weight", "height", "measure", "income")


def is_identifier(column: Any, series: pd.Series) -> bool:
    name = str(column).strip().casefold()
    if name.endswith(("id", "key")):
        return True
    if any(hint in name for hint in NUMERIC_HINTS):
        return False
    return pd.api.types.is_numeric_dtype(series.dtype) and series.notna().any() and series.dropna().nunique() == series.notna().sum()


def parse_number(value: Any) -> Any:
    if pd.isna(value):
        return pd.NA
    if not isinstance(value, str):
        return value
    text = value.strip()
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    text = re.sub(r"[$£€¥,\s]", "", text).replace("%", "")
    return pd.to_numeric(text, errors="coerce")


def quality_score(df: pd.DataFrame) -> float:
    from backend.services.csv_analyzer import assess_quality, compute_statistics, infer_column_types

    types = infer_column_types(df)
    return float(assess_quality(df, types, compute_statistics(df, types))["health_score"])


def automatic_clean(source: pd.DataFrame, outlier_strategy: str = "cap") -> tuple[pd.DataFrame, dict]:
    if outlier_strategy not in {"cap", "remove", "keep"}:
        raise ValueError("outlier_strategy must be cap, remove or keep")
    before_score = quality_score(source)
    original_rows, original_columns = len(source), len(source.columns)
    df = source.copy(deep=True)
    initial_missing = int(source.isna().sum().sum())
    placeholders_converted = invalid_dates = invalid_numeric = text_normalized = 0
    actions: dict[str, str] = {}
    details: dict[str, dict] = {}
    # Drop fully empty rows and exact duplicates before normalization so records
    # that differ only in whitespace remain distinct, matching source semantics.
    blank_cells = df.isna().copy()
    for column in df.select_dtypes(include=["object", "string"]).columns:
        blank_cells[column] = blank_cells[column] | df[column].astype("string").str.strip().eq("").fillna(False)
    empty_mask = blank_cells.all(axis=1) if len(df.columns) else pd.Series(True, index=df.index)
    empty_rows = int(empty_mask.sum())
    df = df.loc[~empty_mask].copy()
    duplicates = int(df.duplicated().sum())
    df = df.drop_duplicates().copy()
    for column in df.select_dtypes(include=["object", "string"]).columns:
        raw = df[column].astype("string")
        clean = raw.str.replace(r"\s+", " ", regex=True).str.strip()
        clean = clean.mask(clean.eq(""), pd.NA)
        placeholder = clean.str.casefold().isin(PLACEHOLDERS).fillna(False)
        placeholders_converted += int(placeholder.sum())
        clean = clean.mask(placeholder, pd.NA)
        text_normalized += int((raw.fillna("") != clean.fillna("")).sum())
        df[column] = clean
    empty_columns = [c for c in df.columns if df[c].isna().all()]
    df = df.drop(columns=empty_columns)
    for col in empty_columns:
        actions[str(col)] = "Removed entirely empty column"

    outlier_details: dict[str, dict] = {}
    outliers_fixed = 0
    invalid_dates_blanked = 0
    for column in list(df.columns):
        series = df[column]
        label = str(column).casefold()
        identifier = is_identifier(column, series)
        date_like = ("date" in label or "time" in label) and not pd.api.types.is_numeric_dtype(series)
        numeric_candidate = pd.api.types.is_numeric_dtype(series) or any(x in label for x in NUMERIC_HINTS)
        parsed = series.map(parse_number) if numeric_candidate and not date_like else None
        nonmissing = series.notna()
        if date_like:
            converted = pd.to_datetime(series, errors="coerce", format="mixed")
            invalid = int((nonmissing & converted.isna()).sum())
            invalid_dates += invalid
            invalid_dates_blanked += invalid
            df[column] = converted
            series = df[column]
            if invalid:
                actions[str(column)] = "Parsed valid dates; blanked invalid dates"
        elif parsed is not None:
            valid = parsed.notna()
            # Convert when the values are predominantly numeric or the header is a strong numeric hint.
            inferred = int(valid.sum()) >= max(1, int(nonmissing.sum() * 0.5))
            if inferred:
                invalid_numeric += int((nonmissing & ~valid).sum())
                df[column] = pd.to_numeric(parsed, errors="coerce")
                if identifier and (df[column].dropna() % 1 == 0).all():
                    df[column] = df[column].astype("Int64")
                series = df[column]
        if pd.api.types.is_numeric_dtype(series) and not identifier:
            numeric = pd.to_numeric(series, errors="coerce")
            impossible = pd.Series(False, index=df.index)
            if "age" in label:
                impossible = (numeric < 0) | (numeric > 120)
            elif any(x in label for x in ("percent", "percentage", "pct")):
                impossible = (numeric < 0) | (numeric > 100)
            elif any(x in label for x in ("price", "salary", "amount", "quantity", "qty")):
                impossible = numeric < 0
            impossible = impossible.fillna(False)
            impossible_count = int(impossible.sum())
            numeric = numeric.mask(impossible)
            outliers_fixed += impossible_count
            valid = numeric.dropna()
            if len(valid) >= 8:
                q1, q3 = valid.quantile([0.25, 0.75])
                iqr = q3 - q1
                low, high = float(q1 - 1.5 * iqr), float(q3 + 1.5 * iqr)
                flagged = numeric.notna() & ((numeric < low) | (numeric > high))
                examples = numeric.loc[flagged].head(10)
                outlier_details[str(column)] = {"count": int(flagged.sum()), "lower_bound": low, "upper_bound": high, "examples": [float(x) for x in examples.tolist()]}
                if outlier_strategy == "cap":
                    outliers_fixed += int(flagged.sum())
                    numeric = numeric.clip(lower=low, upper=high)
                elif outlier_strategy == "remove":
                    df = df.loc[~flagged]
                    numeric = numeric.loc[df.index]
                elif outlier_strategy == "keep":
                    pass
            if numeric.isna().any():
                median = numeric.median()
                if pd.notna(median):
                    numeric = numeric.fillna(median)
            if identifier and pd.api.types.is_float_dtype(numeric) and (numeric.dropna() % 1 == 0).all():
                df[column] = numeric.astype("Int64")
            else:
                df[column] = numeric
            series = df[column]
        elif date_like and series.isna().any():
            # Invalid date strings remain blank; never impute dates.
            pass

        missing_count = int(series.isna().sum())
        if missing_count and not identifier and not date_like:
            values = series.dropna().astype("string")
            unique_count = int(values.nunique())
            low_cardinality = unique_count <= 20 or (len(values) and unique_count / len(values) < 0.05)
            if low_cardinality:
                counts = values.value_counts()
                highest = counts[counts == counts.max()].index.tolist()
                fill = sorted(highest, key=lambda x: (x.casefold(), x))[0]
                # Canonical spelling is the most frequent case-insensitive variant.
                group = series.dropna().astype(str)
                group = group[group.str.casefold() == str(fill).casefold()]
                spelling_counts = group.value_counts()
                fill = sorted(spelling_counts[spelling_counts == spelling_counts.max()].index.tolist(), key=lambda x: (x.casefold(), x))[0]
            else:
                fill = "Unknown"
            df[column] = series.fillna(fill)
            actions[str(column)] = f"Filled {missing_count} missing value(s) with {'mode' if low_cardinality else 'Unknown'}"
        protected_text_column = any(part in label for part in ("id", "sku", "email", "code", "url"))
        if not identifier and not date_like and not protected_text_column and (pd.api.types.is_object_dtype(df[column].dtype) or pd.api.types.is_string_dtype(df[column].dtype)):
            vals = df[column].dropna().astype(str)
            standardizable = vals[~vals.str.contains(r"@|://", regex=True)]
            if "name" in label:
                canonical = standardizable.str.title()
            else:
                folded = standardizable.str.casefold()
                canonical_map = {}
                for key, group in standardizable.groupby(folded):
                    counts = group.value_counts()
                    top = counts[counts == counts.max()].index.tolist()
                    canonical_map[key] = top[0] if len(top) == 1 else str(top[0]).title()
                canonical = standardizable.map(lambda x: canonical_map.get(x.casefold(), x))
            df.loc[canonical.index, column] = canonical
        details[str(column)] = {"missing_before": int(source[column].isna().sum()) if column in source else 0, "missing_after": int(df[column].isna().sum()) if column in df else 0, "data_type": str(df[column].dtype) if column in df else str(source[column].dtype), "action": actions.get(str(column), "No changes needed")}

    from backend.api.cleaning import _quality_report
    outlier_report = _quality_report(df)["possible_outliers"]
    report = {
        "original_rows": original_rows, "cleaned_rows": len(df), "original_columns": original_columns, "cleaned_columns": len(df.columns),
        "missing_values_handled": initial_missing + placeholders_converted + invalid_numeric + invalid_dates,
        "duplicate_rows_removed": duplicates, "empty_rows_removed": empty_rows, "empty_columns_removed": len(empty_columns),
        "invalid_values_handled": invalid_numeric + invalid_dates, "invalid_dates_blanked": invalid_dates_blanked,
        "unresolved_invalid_values": {}, "unresolved_invalid_value_count": 0,
        "invalid_records_removed": max(0, original_rows - empty_rows - duplicates - len(df)),
        "text_values_normalized": text_normalized, "potential_outliers_flagged": sum(x["count"] for x in outlier_details.values()),
        "outlier_details": outlier_details, "column_details": details, "original_missing_values": initial_missing,
        "cleaned_missing_values": int(df.isna().sum().sum()), "cleaning_actions": actions,
        "outliers_fixed": outliers_fixed, "placeholders_converted": placeholders_converted,
        "types_converted": sum(1 for c in source.columns if c in df and str(source[c].dtype) != str(df[c].dtype)),
        "quality_score_before": before_score, "quality_score_after": quality_score(df),
        "missing_values_filled": max(0, initial_missing + placeholders_converted + invalid_numeric - int(df.isna().sum().sum())),
        "outlier_report": outlier_report,
        "changes_sample": changed_cells(source, df),
    }
    return df, report


def changed_cells(before: pd.DataFrame, after: pd.DataFrame, limit: int = 200) -> list[dict]:
    result = []
    common_columns = before.columns.intersection(after.columns)
    common_indices = before.index.intersection(after.index)
    for index in common_indices:
        for column in common_columns:
            old, new = before.at[index, column], after.at[index, column]
            same = (pd.isna(old) and pd.isna(new)) or str(old) == str(new)
            if not same:
                result.append({"row": int(index) + 1 if isinstance(index, int) else str(index), "column": str(column), "before": "" if pd.isna(old) else str(old), "after": "" if pd.isna(new) else str(new)})
                if len(result) >= limit:
                    return result
    return result
