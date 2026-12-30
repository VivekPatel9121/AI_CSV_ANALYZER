"""Deterministic, rule-based insights computed from real statistics.

Every insight is derived from actual calculated values. Nothing is fabricated.
"""

from __future__ import annotations

from typing import Any

from backend.utils.logging import get_logger
from backend.services.currency import format_currency

logger = get_logger("insights")

CORRELATION_STRONG = 0.7
CORRELATION_MODERATE = 0.5


def build_summary(analysis: dict[str, Any]) -> str:
    """Create a short human-readable summary of the dataset."""
    meta = analysis.get("metadata", {})
    quality = analysis.get("quality", {})
    rows = meta.get("row_count", 0)
    cols = meta.get("column_count", 0)
    return (
        f"Dataset contains {rows:,} rows and {cols:,} columns. "
        f"Data quality score is {quality.get('health_score', 0)}/100 with "
        f"{quality.get('total_missing', 0):,} missing values and "
        f"{quality.get('duplicate_rows', 0):,} duplicate rows."
    )


def generate_insights(analysis: dict[str, Any]) -> dict[str, Any]:
    """Generate rule-based insights from the analysis payload."""
    insights: list[dict[str, Any]] = []
    stats = analysis.get("statistics", {})
    quality = analysis.get("quality", {})
    semantics = analysis.get("semantics", {})
    correlations = analysis.get("correlations", [])
    metadata = analysis.get("metadata", {})
    rows = metadata.get("row_count", 0)

    numeric = stats.get("numeric", {})
    currency_map = metadata.get("currency_by_column") or {}
    categorical = stats.get("categorical", {})
    dates = stats.get("date", {})

    # --- Size / structure ---
    insights.append({
        "category": "overview",
        "severity": "info",
        "title": "Dataset size",
        "message": f"The dataset contains {rows:,} rows across {metadata.get('column_count', 0)} columns.",
        "metric": rows,
    })

    # --- Missing data ---
    total_missing = quality.get("total_missing", 0)
    if total_missing > 0:
        insights.append({
            "category": "data_quality",
            "severity": "warning" if quality.get("missing_pct", 0) >= 10 else "info",
            "title": "Missing values present",
            "message": f"{total_missing:,} cells ({quality.get('missing_pct', 0)}%) contain missing values.",
            "metric": total_missing,
        })

    # --- Duplicates ---
    duplicates = quality.get("duplicate_rows", 0)
    if duplicates > 0:
        insights.append({
            "category": "data_quality",
            "severity": "warning",
            "title": "Duplicate rows detected",
            "message": f"{duplicates:,} duplicate rows were found ({quality.get('dup_pct', 0)}% of rows). Consider de-duplicating before analysis.",
            "metric": duplicates,
        })

    # --- Constant columns ---
    for name in quality.get("constant_columns", []):
        insights.append({
            "category": "data_quality",
            "severity": "info",
            "title": f"Constant column: {name}",
            "message": f"Column '{name}' holds a single value for every row, so it adds no distinguishing information.",
        })

    # --- Numeric extremes ---
    for name, s in list(numeric.items())[:6]:
        if s.get("count", 0) == 0:
            continue
        currency = currency_map.get(name)
        formatter = lambda value: format_currency(value, currency) if currency else _fmt(value)
        insights.append({
            "category": "statistics",
            "severity": "info",
            "title": f"Range of {name}",
            "message": f"'{name}' ranges from {formatter(s.get('min'))} to {formatter(s.get('max'))} "
                       f"(mean {formatter(s.get('mean'))}, median {formatter(s.get('median'))}).",
        })

    # --- Outliers ---
    for name, s in numeric.items():
        outliers = s.get("outliers", 0)
        if outliers and s.get("count", 0) and outliers / s["count"] >= 0.03:
            insights.append({
                "category": "statistics",
                "severity": "warning",
                "title": f"Outliers in {name}",
                "message": f"Approximately {outliers:,} values in '{name}' fall outside the 1.5×IQR band "
                           f"({round(outliers / max(s['count'], 1) * 100, 1)}% of non-empty values).",
                "metric": outliers,
            })

    # --- Revenue / quantity insights ---
    revenue_col = semantics.get("revenue")
    quantity_col = semantics.get("quantity")
    category_col = semantics.get("category")

    if revenue_col and revenue_col in numeric:
        r = numeric[revenue_col]
        currency = (metadata.get("currency_by_column") or {}).get(revenue_col)
        amount = format_currency(r.get("sum"), currency)
        average = format_currency(r.get("mean"), currency)
        insights.append({
            "category": "business",
            "severity": "info",
            "title": f"Total {revenue_col}",
            "message": f"Sum of '{revenue_col}' is {amount} across {r.get('count', 0):,} non-empty rows.",
            "metric": r.get("sum"),
        })
        insights.append({
            "category": "business",
            "severity": "info",
            "title": f"Average {revenue_col}",
            "message": f"Average '{revenue_col}' is {average} across {r.get('count', 0):,} non-empty rows.",
            "metric": r.get("mean"),
        })

    if quantity_col and quantity_col in numeric:
        q = numeric[quantity_col]
        insights.append({
            "category": "business",
            "severity": "info",
            "title": f"Total {quantity_col}",
            "message": f"Sum of '{quantity_col}' is {_fmt(q.get('sum'))} across {q.get('count', 0):,} rows.",
            "metric": q.get("sum"),
        })

    if category_col and category_col in categorical:
        c = categorical[category_col]
        if c.get("mode") is not None:
            insights.append({
                "category": "distribution",
                "severity": "info",
                "title": f"Most frequent {category_col}",
                "message": f"'{c['mode']}' is the most common value in '{category_col}' "
                           f"({c.get('mode_count', 0):,} rows, {c.get('mode_pct', 0)}%).",
                "metric": c.get("mode_count"),
            })

    # Dominant categories (>50% share)
    for name, c in categorical.items():
        if c.get("mode_pct", 0) > 50:
            insights.append({
                "category": "distribution",
                "severity": "info",
                "title": f"Dominant category in {name}",
                "message": f"A single value dominates '{name}': '{c.get('mode')}' accounts for "
                           f"{c.get('mode_pct')}% of non-empty values.",
                "metric": c.get("mode_pct"),
            })

    # --- Category + revenue performance ---
    if category_col and revenue_col and category_col in categorical and revenue_col in numeric:
        # Best category by revenue is computed from actual grouping in KPIs; here we
        # only report it if we can safely re-derive it from stored data.
        insights.append({
            "category": "business",
            "severity": "info",
            "title": f"Revenue by {category_col}",
            "message": f"'{revenue_col}' can be analyzed across '{category_col}' — use the Visualizations "
                       f"section to see per-category revenue.",
        })

    # --- Date span ---
    for name, d in dates.items():
        if d.get("min"):
            insights.append({
                "category": "distribution",
                "severity": "info",
                "title": f"Time span of {name}",
                "message": f"'{name}' covers {d.get('min', '')[:10]} to {d.get('max', '')[:10]} "
                           f"({d.get('range_days', 0):,} days).",
                "metric": d.get("range_days"),
            })

    # --- Correlations ---
    for pair in correlations[:5]:
        a, b, r = pair[0], pair[1], pair[2]
        strength = "strong" if abs(r) >= CORRELATION_STRONG else "moderate"
        direction = "positive" if r > 0 else "negative"
        insights.append({
            "category": "correlation",
            "severity": "info",
            "title": f"{strength.capitalize()} {direction} correlation",
            "message": f"'{a}' and '{b}' show a {strength} {direction} linear correlation (r = {r:+.2f}). "
                       f"This indicates a {direction} relationship, not necessarily causation.",
            "metric": r,
        })

    # --- Sparse columns ---
    for name, s in numeric.items():
        if s.get("count", 0) and s["count"] / max(rows, 1) < 0.6:
            insights.append({
                "category": "data_quality",
                "severity": "warning",
                "title": f"Sparse numeric column {name}",
                "message": f"'{name}' is only populated in {round(s['count'] / max(rows, 1) * 100, 1)}% of rows.",
                "metric": s.get("count"),
            })

    if not insights:
        insights.append({
            "category": "overview",
            "severity": "info",
            "title": "No major findings",
            "message": "The dataset did not trigger any notable rule-based findings.",
        })

    insights.sort(key=lambda i: {"danger": 0, "warning": 1, "info": 2}.get(i["severity"], 3))

    return {"insights": insights, "summary": build_summary(analysis)}


def _fmt(value: Any) -> str:
    """Format numbers nicely (compact) for insight messages."""
    if value is None:
        return "N/A"
    if isinstance(value, (int, float)):
        try:
            if abs(float(value)) >= 1_000_000:
                return f"{float(value):,.2f}"
            if isinstance(value, float):
                return f"{value:,.2f}"
            return f"{value:,}"
        except (ValueError, TypeError):
            return str(value)
    return str(value)
