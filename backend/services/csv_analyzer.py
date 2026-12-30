"""Generic CSV analysis engine built on Pandas.

The analyzer is deliberately dataset-agnostic: it detects column types,
computes statistics, assesses data quality, guesses semantic roles and
produces a full JSON-serializable analysis payload. It never assumes the
data represents sales or any other specific domain.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from backend.config import settings
from backend.utils.logging import get_logger
from backend.services.currency import currency_for_column, monetary_columns

logger = get_logger("csv_analyzer")

ENCODING_CANDIDATES = ["utf-8-sig", "utf-8", "latin-1", "cp1252"]

BOOLEAN_MAP = {
    "true": True, "false": False,
    "yes": True, "no": False,
    "y": True, "n": False,
    "1": True, "0": False,
    "on": True, "off": False,
    "1.0": True, "0.0": False,
}

DATE_KW = {
    "date", "time", "day", "month", "year", "week", "created", "updated",
    "timestamp", "datetime", "period", "order_date", "invoice_date",
}
DATE_SUFFIX = ("_at", "_date", "_time", "date", "year", "month")
REVENUE_KW = {"revenue", "sales", "amount", "total", "income", "turnover", "gross", "value"}
QUANTITY_KW = {"quantity", "qty", "units", "volume", "sold", "count", "pieces"}
PRICE_KW = {"price", "cost", "rate", "price_per", "unit_price"}
CATEGORY_KW = {"category", "type", "segment", "department", "region", "country", "channel", "class", "group"}
PRODUCT_KW = {"product", "item", "sku", "product_name", "product_id"}
CUSTOMER_KW = {"customer", "client", "buyer", "customer_id", "customer_name"}
PROFIT_KW = {"profit", "margin", "gross_profit", "net"}
PERCENT_KW = {"percent", "pct", "percentage", "ratio", "rate", "share"}
ID_KW = {"id", "code", "key", "identifier", "no", "number"}


class CsvAnalysisError(Exception):
    """Raised when a CSV cannot be parsed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class LoadResult:
    df: pd.DataFrame
    encoding: str
    delimiter: str
    has_header: bool = True
    truncated: bool = False


# --------------------------------------------------------------------------- #
# Loading / parsing helpers
# --------------------------------------------------------------------------- #
def _detect_encoding(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    for enc in ENCODING_CANDIDATES:
        try:
            raw.decode(enc)
            return enc
        except (UnicodeDecodeError, LookupError):
            continue
    return "latin-1"


def _detect_delimiter(sample: str) -> str:
    try:
        dialect = csv.Sniffer().sniff(sample[:4096], delimiters=",;\t|")
        return dialect.delimiter
    except csv.Error:
        return ","


def load_csv(path: Path) -> LoadResult:
    """Read a CSV file with encoding/delimiter detection and size guards."""
    path = Path(path)
    if not path.exists():
        raise CsvAnalysisError("FILE_NOT_FOUND", "The stored file could not be located.")

    if path.stat().st_size == 0:
        raise CsvAnalysisError("EMPTY_CSV", "The CSV file is empty.")

    encoding = _detect_encoding(path)

    # Read a sample chunk for delimiter sniffing.
    sample_text = ""
    with path.open("r", encoding=encoding, errors="replace") as fh:
        sample_text = fh.read(64 * 1024)
    delimiter = _detect_delimiter(sample_text)

    try:
        df = pd.read_csv(
            path,
            sep=delimiter,
            engine="c",
            encoding=encoding,
            on_bad_lines="error",
            dtype_backend="numpy_nullable",
        )
    except (pd.errors.ParserError, ValueError, UnicodeError) as exc:
        raise CsvAnalysisError(
            "INVALID_CSV", "The file could not be parsed as a valid CSV." 
        ) from exc

    if df is None or df.empty or df.shape[1] == 0:
        raise CsvAnalysisError("EMPTY_CSV", "The CSV file contains no usable data.")

    df.replace(to_replace=r"^\s*$", value=np.nan, regex=True, inplace=True)

    if len(df) > settings.max_rows:
        raise CsvAnalysisError(
            "FILE_TOO_LARGE",
            f"The CSV has more than {settings.max_rows:,} rows, which exceeds the supported limit.",
        )

    return LoadResult(df=df, encoding=encoding, delimiter=delimiter)


def _to_python(value: Any) -> Any:
    """Convert numpy/pandas scalars and NA values to JSON-safe Python values."""
    if value is None:
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        number = float(value)
        return None if math.isnan(number) else round(number, 6)
    if isinstance(value, np.datetime64):
        return str(value)
    if isinstance(value, np.ndarray):
        return [_to_python(v) for v in value.tolist()]
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        number = float(value)
        return None if math.isnan(number) else value
    if isinstance(value, str):
        return value
    try:
        if bool(pd.isna(value)):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


# --------------------------------------------------------------------------- #
# Column type detection
# --------------------------------------------------------------------------- #
def _sample_series(series: pd.Series, limit: int = 300) -> pd.Series:
    non_null = series.dropna()
    if len(non_null) <= limit:
        return non_null
    rng = np.random.default_rng(42)
    idx = rng.choice(len(non_null), size=limit, replace=False)
    return non_null.iloc[np.sort(idx)]


def _looks_boolean(series: pd.Series) -> bool:
    non_null = series.dropna()
    if len(non_null) == 0 or non_null.nunique() > 2:
        return False
    values = {str(v).strip().lower() for v in non_null.unique()}
    if len(values) == 1:
        return False
    return all(v in BOOLEAN_MAP for v in values)


def _looks_date(series: pd.Series) -> bool:
    sample = _sample_series(series, 200)
    if len(sample) < 2:
        return False
    sample = sample.astype(str).str.strip()
    parsed = pd.to_datetime(sample, errors="coerce", format="mixed")
    success = int(parsed.notna().sum())
    return success / len(sample) >= 0.8


def _looks_numeric(series: pd.Series) -> bool:
    sample = _sample_series(series, 300).astype(str).str.strip()
    sample = sample[sample != ""]
    if len(sample) < 2:
        return False
    parsed = pd.to_numeric(sample, errors="coerce")
    success = int(parsed.notna().sum())
    return success / len(sample) >= 0.9


def _coerce_date(series: pd.Series) -> pd.Series:
    return pd.to_datetime(series, errors="coerce", format="mixed")


def _coerce_numeric(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def infer_column_types(df: pd.DataFrame) -> dict[str, str]:
    """Return {column: inferred_type} where type is one of:
    numeric | date | boolean | categorical | text | constant.
    """
    inferred: dict[str, str] = {}
    for name in df.columns:
        series = df[name]
        dtype = series.dtype
        if pd.api.types.is_bool_dtype(dtype) or (
            not pd.api.types.is_numeric_dtype(dtype)
            and (pd.api.types.is_object_dtype(dtype) or isinstance(dtype, pd.StringDtype))
        ):
            if series.dropna().nunique() <= 1:
                inferred[name] = "constant"
                continue
            if pd.api.types.is_bool_dtype(dtype):
                inferred[name] = "boolean"
                continue
            if _looks_boolean(series):
                inferred[name] = "boolean"
                continue
            if _looks_date(series):
                inferred[name] = "date"
                continue
            if _looks_numeric(series):
                inferred[name] = "numeric"
                continue
            unique_count = series.nunique(dropna=True)
            inferred[name] = "categorical" if unique_count / max(len(series.dropna()), 1) < 0.5 else "text"
            continue
        if pd.api.types.is_datetime64_any_dtype(dtype):
            inferred[name] = "date"
            continue
        if pd.api.types.is_numeric_dtype(dtype):
            if series.dropna().nunique() <= 1:
                inferred[name] = "constant"
            else:
                inferred[name] = "numeric"
            continue
        inferred[name] = "text"
    return inferred


# --------------------------------------------------------------------------- #
# Semantic column detection
# --------------------------------------------------------------------------- #
def _norm(name: str) -> str:
    return str(name).strip().lower().replace("_", "").replace("-", "").replace(" ", "")


def detect_semantics(df: pd.DataFrame, types: dict[str, str]) -> dict[str, str | None]:
    """Guess semantic roles (revenue, quantity, price, date, category, ...)."""
    roles: dict[str, str | None] = {
        "revenue": None, "quantity": None, "price": None, "date": None,
        "category": None, "product": None, "customer": None, "id": None,
        "profit": None, "percent": None,
    }

    def _score(name: str, keywords: set[str], suffixes: tuple[str, ...] = ()) -> int:
        base = _norm(name)
        score = 0
        for kw in keywords:
            k = _norm(kw)
            if base == k:
                score += 3
            elif k in base:
                score += 2
        for sfx in suffixes:
            if name.strip().lower().endswith(sfx):
                score += 1
        return score

    for name in df.columns:
        ctype = types.get(name, "text")
        best_role: str | None = None
        best_score = 0

        candidates: list[tuple[str, set[str], tuple[str, ...]]] = [
            ("revenue", REVENUE_KW, ("revenue", "amount", "sales", "total", "value")),
            ("quantity", QUANTITY_KW, ("qty", "quantity", "count")),
            ("price", PRICE_KW, ("price", "cost", "rate")),
            ("profit", PROFIT_KW, ("profit", "margin")),
            ("percent", PERCENT_KW, ("pct", "rate")),
            ("date", DATE_KW, ("_at", "_date", "date")),
            ("category", CATEGORY_KW, ("category", "type", "segment")),
            ("product", PRODUCT_KW, ("product", "item")),
            ("customer", CUSTOMER_KW, ("customer", "client")),
            ("id", ID_KW, ()),
        ]
        for role, kws, sfxs in candidates:
            score = _score(name, kws, sfxs)
            if score > best_score:
                best_score = score
                best_role = role

        if best_role is None or best_score == 0:
            continue

        # Only assign roles that are data-type compatible.
        if best_role in {"revenue", "quantity", "price", "profit", "percent"} and ctype != "numeric":
            continue
        if best_role == "date" and ctype not in {"date"}:
            if ctype != "numeric":  # allow 'year' stored as int
                continue
        if best_role in {"category", "product", "customer"} and ctype not in {"categorical", "text", "constant"}:
            continue
        if best_role == "id" and ctype not in {"categorical", "text", "constant", "numeric"}:
            continue

        if roles[best_role] is None:
            roles[best_role] = name

    return roles


# --------------------------------------------------------------------------- #
# Statistics
# --------------------------------------------------------------------------- #
def _numeric_stats(series: pd.Series) -> dict[str, Any]:
    num = _coerce_numeric(series)
    non_null = num.dropna()
    stats: dict[str, Any] = {
        "count": int(non_null.shape[0]),
        "missing": int(series.isna().sum()),
    }
    if non_null.empty:
        return stats
    q1, q2, q3 = non_null.quantile([0.25, 0.5, 0.75])
    iqr = float(q3 - q1)
    lo = float(q1 - 1.5 * iqr)
    hi = float(q3 + 1.5 * iqr)
    outlier_count = int(((non_null < lo) | (non_null > hi)).sum())
    stats.update(
        {
            "mean": _to_python(non_null.mean()),
            "median": _to_python(q2),
            "std": _to_python(non_null.std(ddof=0)),
            "min": _to_python(non_null.min()),
            "max": _to_python(non_null.max()),
            "sum": _to_python(non_null.sum()),
            "q1": _to_python(q1),
            "q3": _to_python(q3),
            "range": _to_python(non_null.max() - non_null.min()),
            "outliers": outlier_count,
        }
    )
    return stats


def _category_stats(series: pd.Series) -> dict[str, Any]:
    non_null = series.dropna().astype(str).str.strip()
    counts = non_null.value_counts()
    stats: dict[str, Any] = {
        "count": int(len(non_null)),
        "missing": int(series.isna().sum()),
        "unique": int(non_null.nunique()),
    }
    if counts.empty:
        return stats
    mode = counts.index[0]
    stats["mode"] = _to_python(mode)
    stats["mode_count"] = int(counts.iloc[0])
    stats["mode_pct"] = round(float(counts.iloc[0] / max(len(non_null), 1) * 100), 2)
    top = [[_to_python(k), int(v)] for k, v in counts.head(8).items()]
    stats["top"] = top
    return stats


def _date_stats(series: pd.Series) -> dict[str, Any]:
    dates = _coerce_date(series)
    non_null = dates.dropna()
    stats: dict[str, Any] = {
        "count": int(non_null.shape[0]),
        "missing": int(series.isna().sum()),
    }
    if non_null.empty:
        return stats
    stats["min"] = non_null.min().isoformat()
    stats["max"] = non_null.max().isoformat()
    stats["range_days"] = int((non_null.max() - non_null.min()).days)
    return stats


def _boolean_stats(series: pd.Series) -> dict[str, Any]:
    def _to_bool(v: Any) -> Any:
        if isinstance(v, bool):
            return v
        mapped = BOOLEAN_MAP.get(str(v).strip().lower())
        return bool(mapped) if mapped is not None else None

    mapped = series.dropna().map(_to_bool)
    stats: dict[str, Any] = {
        "count": int(mapped.shape[0]),
        "missing": int(series.isna().sum()),
        "true_count": int(mapped.sum() if mapped.notna().any() else 0),
        "false_count": int((mapped == False).sum() if mapped.notna().any() else 0),  # noqa: E712
    }
    return stats


def compute_statistics(df: pd.DataFrame, types: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Compute per-column statistics grouped by inferred type."""
    result: dict[str, dict[str, Any]] = {"numeric": {}, "categorical": {}, "text": {}, "date": {}, "boolean": {}}
    for name in df.columns:
        ctype = types.get(name, "text")
        series = df[name]
        if ctype == "numeric":
            result["numeric"][name] = _numeric_stats(series)
        elif ctype == "boolean":
            result["boolean"][name] = _boolean_stats(series)
        elif ctype == "date":
            result["date"][name] = _date_stats(series)
        elif ctype == "constant":
            result["categorical"][name] = _category_stats(series)
        else:
            result[ctype][name] = _category_stats(series)
    return {k: v for k, v in result.items() if v}


def compute_correlations(df: pd.DataFrame, types: dict[str, str]) -> list[list[Any]]:
    """Return top numeric correlation pairs with |r| >= 0.5, sorted by strength."""
    numeric_cols = [name for name, t in types.items() if t == "numeric"]
    if len(numeric_cols) < 2:
        return []
    sub = df[numeric_cols].apply(_coerce_numeric)
    corr = sub.corr(numeric_only=True)
    pairs: list[tuple[float, str, str]] = []
    cols = list(corr.columns)
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            r = corr.loc[a, b]
            if r is not None and not pd.isna(r) and abs(float(r)) >= 0.5:
                pairs.append((abs(float(r)), a, b, float(r)))
    pairs.sort(key=lambda item: item[0], reverse=True)
    return [[b, c, round(r, 4)] for _abs, b, c, r in pairs[:12]]


# --------------------------------------------------------------------------- #
# Data quality
# --------------------------------------------------------------------------- #
def assess_quality(df: pd.DataFrame, types: dict[str, str], statistics: dict) -> dict[str, Any]:
    """Compute overall health score plus detailed quality warnings."""
    total_cells = df.shape[0] * df.shape[1]
    total_missing = int(df.isna().sum().sum())
    missing_pct = round(total_missing / total_cells * 100, 2) if total_cells else 0.0

    duplicate_rows = int(df.duplicated().sum())
    dup_pct = round(duplicate_rows / max(len(df), 1) * 100, 2)

    completeness = max(0.0, 100.0 - missing_pct)
    duplicates = max(0.0, 100.0 - dup_pct)

    inconsistent_types = [
        name for name, t in types.items() if t == "text"
    ]
    consistency = max(0.0, 100.0 - (len(inconsistent_types) / max(len(types), 1)) * 100)

    # Uniqueness: average unique-ratio across columns.
    unique_ratios = []
    for name in df.columns:
        non_null = df[name].dropna()
        if len(non_null) == 0:
            continue
        unique_ratios.append(min(1.0, non_null.nunique() / max(len(non_null), 1)))
    uniqueness = round(float(np.mean(unique_ratios)) * 100, 2) if unique_ratios else 100.0

    health_score = round(
        0.4 * completeness + 0.2 * duplicates + 0.2 * consistency + 0.2 * uniqueness, 1
    )
    health_score = max(0.0, min(100.0, health_score))

    constant_columns = [name for name, t in types.items() if t == "constant"]

    warnings: list[dict[str, Any]] = []
    for name, t in types.items():
        non_null = df[name].dropna()
        if len(non_null) == 0:
            warnings.append({
                "severity": "danger",
                "message": f"Column '{name}' is completely empty ({df[name].isna().sum()} missing values).",
            })
            continue
        if t != "date":
            missing = int(df[name].isna().sum())
            pct = round(missing / len(df[name]) * 100, 2)
            if pct >= 40:
                warnings.append({"severity": "danger", "message": f"{pct}% of values are missing in '{name}' ({missing} values)."})
            elif pct >= 10:
                warnings.append({"severity": "warning", "message": f"{pct}% of values are missing in '{name}' ({missing} values)."})
            elif pct > 0:
                warnings.append({"severity": "info", "message": f"{pct}% of values are missing in '{name}' ({missing} values)."})

    if duplicate_rows > 0:
        warnings.append({
            "severity": "warning",
            "message": f"{duplicate_rows} duplicate rows detected ({dup_pct}% of the dataset).",
        })

    for name in constant_columns:
        warnings.append({
            "severity": "info",
            "message": f"Column '{name}' has a single constant value and carries little analytical signal.",
        })

    numeric_stats = statistics.get("numeric", {})
    for name, stats in numeric_stats.items():
        outliers = stats.get("outliers", 0)
        if outliers and outliers / max(len(df), 1) > 0.02:
            warnings.append({
                "severity": "warning",
                "message": f"Column '{name}' has {outliers} potential outliers ({round(outliers / max(len(df), 1) * 100, 1)}% of rows).",
            })

    return {
        "health_score": health_score,
        "total_cells": total_cells,
        "total_missing": total_missing,
        "missing_pct": missing_pct,
        "duplicate_rows": duplicate_rows,
        "dup_pct": dup_pct,
        "constant_columns": constant_columns,
        "components": {
            "completeness": round(completeness, 1),
            "duplicates": round(duplicates, 1),
            "consistency": round(consistency, 1),
            "uniqueness": uniqueness,
        },
        "warnings": warnings,
    }


# --------------------------------------------------------------------------- #
# KPI detection
# --------------------------------------------------------------------------- #
def build_kpis(df: pd.DataFrame, semantics: dict[str, str | None], statistics: dict, quality: dict) -> list[dict[str, Any]]:
    """Build dashboard KPIs, only including metrics the dataset truly supports."""
    kpis: list[dict[str, Any]] = [
        {"label": "Total Rows", "value": int(len(df)), "icon": "table", "hint": "Data rows"},
        {"label": "Total Columns", "value": int(df.shape[1]), "icon": "columns", "hint": "Fields"},
        {"label": "Missing Values", "value": int(quality.get("total_missing", 0)), "icon": "exclamation", "hint": f"{quality.get('missing_pct', 0)}% of cells"},
        {"label": "Duplicate Rows", "value": int(quality.get("duplicate_rows", 0)), "icon": "copy", "hint": f"{quality.get('dup_pct', 0)}% of rows"},
    ]
    numeric = statistics.get("numeric", {})
    categorical = statistics.get("categorical", {})
    dates = statistics.get("date", {})

    revenue_col = semantics.get("revenue")
    quantity_col = semantics.get("quantity")
    category_col = semantics.get("category")
    date_col = semantics.get("date")

    if revenue_col and revenue_col in numeric:
        revenue_series = _coerce_numeric(df[revenue_col])
        total_rev = revenue_series.sum()
        avg_rev = revenue_series.mean()
        kpis.append({"label": "Total Revenue", "column": revenue_col, "value": _to_python(total_rev), "icon": "cash", "hint": f"Sum of {revenue_col}", "format": "number"})
        kpis.append({"label": "Average Revenue", "column": revenue_col, "value": _to_python(avg_rev), "icon": "graph-up", "hint": f"Mean of {revenue_col}", "format": "number"})

    if quantity_col and quantity_col in numeric:
        total_qty = _coerce_numeric(df[quantity_col]).sum()
        kpis.append({"label": "Total Quantity", "value": _to_python(total_qty), "icon": "boxes", "hint": f"Sum of {quantity_col}", "format": "number"})

    if category_col and category_col in df.columns:
        cat_non_null = df[category_col].dropna().astype(str).str.strip()
        if len(cat_non_null):
            mode = cat_non_null.mode().iloc[0]
            kpis.append({"label": "Top Category", "value": mode[:28], "icon": "tag", "hint": f"Most frequent in {category_col}"})

    if category_col and revenue_col and category_col in df.columns and revenue_col in df.columns:
        grouped = df[[category_col, revenue_col]].copy()
        grouped[category_col] = grouped[category_col].astype(str).str.strip()
        grouped[revenue_col] = _coerce_numeric(grouped[revenue_col]).fillna(0)
        by_cat = grouped.groupby(category_col, as_index=False)[revenue_col].sum()
        if not by_cat.empty:
            best = by_cat.sort_values(revenue_col, ascending=False).iloc[0]
            kpis.append({
                "label": "Best Category", "value": str(best[category_col])[:28],
                "icon": "trophy", "hint": f"Top {revenue_col} by {category_col}",
            })

    if date_col and date_col in dates:
        d = dates[date_col]
        if "min" in d and "max" in d:
            kpis.append({"label": "Date Range", "value": f"{d['min'][:10]} → {d['max'][:10]}", "icon": "calendar", "hint": f"Span: {d.get('range_days', 0):,} days"})

    return kpis


# --------------------------------------------------------------------------- #
# Main entry point
# --------------------------------------------------------------------------- #
def analyze_file(path: Path) -> dict[str, Any]:
    """Run the full analysis pipeline and return a JSON-serializable payload."""
    load = load_csv(path)
    df = load.df
    df.columns = [str(c) for c in df.columns]

    types = infer_column_types(df)
    statistics = compute_statistics(df, types)
    quality = assess_quality(df, types, statistics)
    semantics = detect_semantics(df, types)
    money_columns = monetary_columns(semantics)
    currencies = {name: currency_for_column(name, df[name]) for name in money_columns}
    correlations = compute_correlations(df, types)
    kpis = build_kpis(df, semantics, statistics, quality)

    column_info = []
    for name in df.columns:
        ctype = types.get(name, "text")
        col_stats = None
        for group in statistics.values():
            if name in group:
                col_stats = group[name]
                break
        missing = int(df[name].isna().sum())
        missing_pct = round(missing / max(len(df), 1) * 100, 2)
        column_info.append({
            "name": name,
            "inferred_type": ctype,
            "pandas_dtype": str(df[name].dtype),
            "unique_count": int(df[name].nunique(dropna=True)),
            "missing_count": missing,
            "missing_pct": missing_pct,
            "stats": col_stats or {},
        })

    preview_headers = list(df.columns)
    preview_rows: list[dict[str, Any]] = []
    for idx in range(min(20, len(df))):
        preview_rows.append({"index": idx, "cells": [_to_python(v) for v in df.iloc[idx].tolist()]})

    return {
        "metadata": {
            "row_count": int(len(df)),
            "column_count": int(df.shape[1]),
            "encoding": load.encoding,
            "delimiter": load.delimiter,
            "monetary_columns": money_columns,
            "currency_by_column": currencies,
        },
        "columns": column_info,
        "quality": quality,
        "statistics": statistics,
        "semantics": {k: v for k, v in semantics.items()},
        "kpis": kpis,
        "correlations": correlations,
        "preview": {"headers": preview_headers, "rows": preview_rows},
    }
