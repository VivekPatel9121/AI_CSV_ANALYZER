"""Report generation: PDF, JSON and CSV summary exports.

Reports are built from the stored analysis payload only (no raw CSV dump), so
every figure in the report matches the dashboard exactly. Nothing is hard-coded;
missing values, duplicates, statistics, insights and correlations all come from
the actual analyzed dataset.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from backend.utils.logging import get_logger
from backend.services.currency import format_currency

logger = get_logger("report_service")

BRAND = colors.HexColor("#0d6efd")
ACCENT = colors.HexColor("#4f46e5")
MUTED = colors.HexColor("#555555")
LIGHT = colors.HexColor("#f6f8fb")

_MAX_COLUMNS = 60
_MAX_INSIGHTS = 30


# --------------------------------------------------------------------------- #
# Text helpers
# --------------------------------------------------------------------------- #
def _latin(text: str) -> str:
    """Make arbitrary text safe for Latin-1 PDF fonts."""
    return text.encode("latin-1", errors="replace").decode("latin-1")


def _esc(value: Any) -> str:
    """Escape text for Paragraph markup and keep it Latin-1 safe."""
    text = str(value)
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return _latin(text)


def _safe(value: Any) -> str:
    """Make arbitrary text safe for plain table cells (no markup)."""
    return _latin(str(value))


def _fmt_number(value: Any) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, float):
        return f"{value:,.2f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


_fmt = _fmt_number


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Styles
# --------------------------------------------------------------------------- #
def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "cover_eyebrow": ParagraphStyle(
            "cover_eyebrow", parent=base["Title"], fontSize=11,
            textColor=MUTED, spaceAfter=2, alignment=TA_CENTER,
        ),
        "cover_title": ParagraphStyle(
            "cover_title", parent=base["Title"], fontSize=22,
            textColor=colors.HexColor("#111827"), spaceAfter=6, alignment=TA_CENTER,
        ),
        "cover_sub": ParagraphStyle(
            "cover_sub", parent=base["BodyText"], fontSize=10,
            textColor=MUTED, alignment=TA_CENTER, leading=14,
        ),
        "h2": ParagraphStyle(
            "h2", parent=base["Heading2"], fontSize=13, textColor=BRAND,
            spaceBefore=14, spaceAfter=5,
        ),
        "h3": ParagraphStyle(
            "h3", parent=base["Heading3"], fontSize=10.5,
            textColor=colors.HexColor("#111827"), spaceBefore=9, spaceAfter=3,
        ),
        "body": ParagraphStyle(
            "body", parent=base["BodyText"], fontSize=9, leading=13,
        ),
        "bullet": ParagraphStyle(
            "bullet", parent=base["BodyText"], fontSize=8.8, leading=12.5,
            leftIndent=8, bulletIndent=0, spaceAfter=2,
        ),
        "small": ParagraphStyle(
            "small", parent=base["BodyText"], fontSize=7.8, leading=10.5,
            textColor=MUTED,
        ),
    }


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #
def build_pdf(dataset: dict[str, Any], analysis: dict[str, Any]) -> bytes:
    """Render a structured, multi-page PDF report and return raw bytes."""
    buffer = io.BytesIO()
    doc = SimpleTemplate(buffer, pagesize=A4)
    styles = _styles()
    story: list[Any] = []

    _cover(story, dataset, analysis, styles)

    _section(story, "1. Executive Summary", styles)
    _executive_summary(story, dataset, analysis, styles)

    _section(story, "2. Dataset Overview", styles)
    _dataset_overview(story, dataset, analysis, styles)

    _section(story, "3. Column Analysis", styles)
    _column_analysis(story, analysis, styles)

    _section(story, "4. Statistical Summary", styles)
    _statistical_summary(story, analysis, styles)

    _section(story, "5. Categorical Analysis", styles)
    _categorical_analysis(story, analysis, styles)

    _section(story, "6. Data Quality", styles)
    _data_quality(story, analysis, styles)

    _section(story, "7. Key Insights", styles)
    _key_insights(story, analysis, styles)

    _section(story, "8. AI Insights", styles)
    _ai_insights(story, analysis, styles)

    _section(story, "9. Recommendations", styles)
    _recommendations(story, analysis, styles)

    _section(story, "10. Conclusion", styles)
    _conclusion(story, analysis, styles)

    story.append(Spacer(1, 16))
    story.append(Paragraph(
        _esc(f"Report generated on {_now_iso()} (UTC) from the analyzed dataset."),
        styles["small"],
    ))
    story.append(Paragraph(
        "Generated by AI CSV Analyzer. AI content is advisory and based on the dataset summary provided.",
        styles["small"],
    ))

    doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return buffer.getvalue()


def _page_footer(canvas: Any, doc: Any) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(16 * mm, 10 * mm, "AI CSV Analyzer — Data Analysis Report")
    canvas.drawRightString(A4[0] - 16 * mm, 10 * mm, f"Page {doc.page}")
    canvas.restoreState()


def _section(story: list[Any], title: str, styles: dict) -> None:
    story.append(Paragraph(_esc(title), styles["h2"]))


def _cover(story: list[Any], dataset: dict[str, Any], analysis: dict[str, Any], styles: dict) -> None:
    meta = analysis.get("metadata", {})
    story.append(Paragraph("AI CSV ANALYZER", styles["cover_eyebrow"]))
    story.append(Paragraph("DATA ANALYSIS REPORT", styles["cover_title"]))
    story.append(Paragraph(
        _esc(f"Dataset: {dataset.get('original_filename', 'Unnamed dataset')}"),
        styles["cover_sub"],
    ))
    story.append(Paragraph(
        _esc(
            f"{meta.get('row_count', 0):,} rows · {meta.get('column_count', 0)} columns "
            f"· Generated {_now_iso()} (UTC)"
        ),
        styles["cover_sub"],
    ))
    story.append(Spacer(1, 10))

    rule = Table([[""]], colWidths=[None])
    rule.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, -1), 1.4, ACCENT),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(rule)
    story.append(Spacer(1, 6))

    table_rows: list[list[str]] = []
    table_rows.append(["Rows", _fmt_number(meta.get("row_count"))])
    table_rows.append(["Columns", _fmt_number(meta.get("column_count"))])
    table_rows.append(["Analysis date", _now_iso()])
    if dataset.get("original_filename"):
        table_rows.append(["Source file", _safe(dataset.get("original_filename"))])
    _table(story, table_rows, styles, header=False)


# --------------------------------------------------------------------------- #
# Section builders
# --------------------------------------------------------------------------- #
def _executive_summary(story: list[Any], dataset: dict[str, Any], analysis: dict[str, Any], styles: dict) -> None:
    insights_payload = analysis.get("insights") or {}
    summary = insights_payload.get("summary") or _fallback_summary(analysis)
    story.append(Paragraph(_esc(summary), styles["body"]))
    story.append(Spacer(1, 4))

    quality = analysis.get("quality", {})
    meta = analysis.get("metadata", {})
    kpis = analysis.get("kpis", [])
    findings: list[str] = []

    findings.append(
        f"Data quality score: {quality.get('health_score', 0)}/100 "
        f"({quality.get('total_missing', 0):,} missing cells, "
        f"{quality.get('duplicate_rows', 0):,} duplicate rows)."
    )

    kpi_map = {str(k.get("label")): k for k in kpis}
    for label in ("Total Revenue", "Total Quantity", "Top Category", "Best Category"):
        if label in kpi_map and kpi_map[label].get("value") not in (None, ""):
            kpi = kpi_map[label]
            value = format_currency(kpi["value"], kpi.get("currency_code")) if kpi.get("format") == "currency" else _fmt(kpi["value"])
            findings.append(f"{label}: {value}.")

    correlations = analysis.get("correlations", [])
    for pair in correlations[:2]:
        a, b, r = pair[0], pair[1], pair[2]
        direction = "positive" if r > 0 else "negative"
        findings.append(
            f"A {direction} correlation of {abs(r):.2f} was detected between '{a}' and '{b}'."
        )

    if findings:
        story.append(Paragraph("Highlights from the analysis:", styles["h3"]))
        for item in findings[:6]:
            story.append(Paragraph(_esc("• " + item), styles["bullet"]))


def _fallback_summary(analysis: dict[str, Any]) -> str:
    meta = analysis.get("metadata", {})
    quality = analysis.get("quality", {})
    return (
        f"Dataset contains {meta.get('row_count', 0):,} rows and "
        f"{meta.get('column_count', 0):,} columns. Data quality score is "
        f"{quality.get('health_score', 0)}/100 with "
        f"{quality.get('total_missing', 0):,} missing values and "
        f"{quality.get('duplicate_rows', 0):,} duplicate rows."
    )


def _dataset_overview(story: list[Any], dataset: dict[str, Any], analysis: dict[str, Any], styles: dict) -> None:
    meta = analysis.get("metadata", {})
    quality = analysis.get("quality", {})
    rows: list[list[str]] = [
        ["Rows", _fmt_number(meta.get("row_count"))],
        ["Columns", _fmt_number(meta.get("column_count"))],
        ["Encoding", _safe(meta.get("encoding", "utf-8"))],
        ["Delimiter", _safe(meta.get("delimiter", ","))],
        ["Data health score", f"{quality.get('health_score', 0)} / 100"],
        ["Missing values", f"{_fmt_number(quality.get('total_missing'))} ({quality.get('missing_pct', 0)}%)"],
        ["Duplicate rows", _fmt_number(quality.get("duplicate_rows"))],
    ]

    type_counts: dict[str, int] = {}
    for column in analysis.get("columns", []):
        t = column.get("inferred_type", "text")
        type_counts[t] = type_counts.get(t, 0) + 1
    if type_counts:
        summary_types = ", ".join(f"{t} × {c}" for t, c in sorted(type_counts.items()))
        rows.append(["Column types", _safe(summary_types)])

    _table(story, rows, styles, header=False)
    story.append(Spacer(1, 3))


def _column_analysis(story: list[Any], analysis: dict[str, Any], styles: dict) -> None:
    columns = analysis.get("columns", [])
    if not columns:
        story.append(Paragraph("No column metadata was stored for this dataset.", styles["body"]))
        return
    rows: list[list[str]] = [
        ["Column", "Data type", "Missing", "Missing %", "Unique values"]
    ]
    for column in columns[:_MAX_COLUMNS]:
        rows.append([
            _safe(column.get("name", "")),
            _safe(column.get("inferred_type", "text")),
            _fmt_number(column.get("missing_count")),
            f"{column.get('missing_pct', 0)}%",
            _fmt_number(column.get("unique_count")),
        ])
    _table(story, rows, styles)
    if len(columns) > _MAX_COLUMNS:
        story.append(Paragraph(
            f"Showing the first {_MAX_COLUMNS} of {len(columns)} columns.",
            styles["small"],
        ))


def _statistical_summary(story: list[Any], analysis: dict[str, Any], styles: dict) -> None:
    stats = analysis.get("statistics", {})
    numeric = stats.get("numeric", {})
    if numeric:
        story.append(Paragraph("Numeric columns", styles["h3"]))
        rows: list[list[str]] = [
            ["Column", "Count", "Mean", "Median", "Std", "Min", "25%", "75%", "Max", "Sum", "Outliers"]
        ]
        for name, s in list(numeric.items())[:_MAX_COLUMNS]:
            currency = (analysis.get("metadata") or {}).get("currency_by_column", {}).get(name)
            rows.append([
                _safe(name), _fmt_number(s.get("count")), format_currency(s.get("mean"), currency),
                format_currency(s.get("median"), currency), format_currency(s.get("std"), currency),
                format_currency(s.get("min"), currency), format_currency(s.get("q1"), currency),
                format_currency(s.get("q3"), currency), format_currency(s.get("max"), currency),
                format_currency(s.get("sum"), currency), _fmt_number(s.get("outliers")),
            ])
        _table(story, rows, styles)

    dates = stats.get("date", {})
    if dates:
        story.append(Paragraph("Date columns", styles["h3"]))
        rows = [["Column", "Min", "Max", "Span (days)", "Count"]]
        for name, s in list(dates.items())[:_MAX_COLUMNS]:
            rows.append([
                _safe(name), _safe((s.get("min") or "")[:10]), _safe((s.get("max") or "")[:10]),
                _fmt_number(s.get("range_days")), _fmt_number(s.get("count")),
            ])
        _table(story, rows, styles)

    booleans = stats.get("boolean", {})
    if booleans:
        story.append(Paragraph("Boolean columns", styles["h3"]))
        rows = [["Column", "True", "False", "Missing"]]
        for name, s in list(booleans.items())[:_MAX_COLUMNS]:
            rows.append([
                _safe(name), _fmt_number(s.get("true_count")),
                _fmt_number(s.get("false_count")), _fmt_number(s.get("missing")),
            ])
        _table(story, rows, styles)

    if not (numeric or dates or booleans):
        story.append(Paragraph("No numeric, date or boolean columns were detected.", styles["body"]))


def _categorical_analysis(story: list[Any], analysis: dict[str, Any], styles: dict) -> None:
    stats = analysis.get("statistics", {})
    categorical = dict(stats.get("categorical", {}))

    if not categorical:
        story.append(Paragraph("No categorical columns were detected.", styles["body"]))
        return

    for col_name, s in list(categorical.items())[:_MAX_COLUMNS]:
        story.append(Paragraph(_safe(col_name), styles["h3"]))
        summary_rows: list[list[str]] = [
            ["Unique values", _fmt_number(s.get("unique"))],
            ["Most frequent", _safe(s.get("mode") or "N/A")],
            ["Frequency", _fmt_number(s.get("mode_count"))],
            ["Share", f"{s.get('mode_pct', 0)}%"],
        ]
        _table(story, summary_rows, styles, header=False)

        top = s.get("top") or []
        if top:
            story.append(Paragraph("Top categories", styles["small"]))
            rows: list[list[str]] = [["Value", "Frequency", "Share"]]
            total = s.get("count") or 1
            for value, count in top[:10]:
                share = round(float(count) / max(total, 1) * 100, 2)
                rows.append([_safe(value), _fmt_number(count), f"{share}%"])
            _table(story, rows, styles)


def _data_quality(story: list[Any], analysis: dict[str, Any], styles: dict) -> None:
    quality = analysis.get("quality", {})
    rows: list[list[str]] = [
        ["Data health score", f"{quality.get('health_score', 0)} / 100"],
        ["Total cells", _fmt_number(quality.get("total_cells"))],
        ["Missing values", f"{_fmt_number(quality.get('total_missing'))} ({quality.get('missing_pct', 0)}%)"],
        ["Duplicate rows", f"{_fmt_number(quality.get('duplicate_rows'))} ({quality.get('dup_pct', 0)}%)"],
        ["Constant columns", _safe(", ".join(quality.get("constant_columns", [])) or "none")],
    ]
    _table(story, rows, styles, header=False)
    story.append(Spacer(1, 3))

    warnings = quality.get("warnings", [])
    if warnings:
        story.append(Paragraph("Warnings", styles["h3"]))
        for warning in warnings[:_MAX_INSIGHTS]:
            story.append(Paragraph(
                _esc(f"• [{warning.get('severity', 'info')}] {warning.get('message', '')}"),
                styles["bullet"],
            ))

    stats = analysis.get("statistics", {})
    numeric = stats.get("numeric", {})
    outlier_cols = [
        (name, s.get("outliers", 0))
        for name, s in numeric.items()
        if s.get("outliers", 0) > 0
    ]
    if outlier_cols:
        story.append(Paragraph("Outliers (1.5 × IQR band)", styles["h3"]))
        rows = [["Column", "Outlier count"]]
        for name, count in outlier_cols[:10]:
            rows.append([_safe(name), _fmt_number(count)])
        _table(story, rows, styles)


def _key_insights(story: list[Any], analysis: dict[str, Any], styles: dict) -> None:
    insights = (analysis.get("insights") or {}).get("insights", [])
    if not insights:
        story.append(Paragraph("No rule-based insights were generated for this dataset.", styles["body"]))
        return
    for insight in insights[:_MAX_INSIGHTS]:
        title = insight.get("title", "")
        message = insight.get("message", "")
        story.append(Paragraph(
            f"<b>[{_esc(insight.get('severity', 'info'))}] {_esc(title)}</b><br/>{_esc(message)}",
            styles["bullet"],
        ))
        story.append(Spacer(1, 3))


def _ai_insights(story: list[Any], analysis: dict[str, Any], styles: dict) -> None:
    ai_analysis = analysis.get("ai_analysis")
    if ai_analysis:
        for chunk in _chunk_text(str(ai_analysis), 3800):
            story.append(Paragraph(_esc(chunk), styles["body"]))
            story.append(Spacer(1, 4))
    else:
        story.append(Paragraph(
            "AI insights were not included because no valid Groq API connection was available. "
            "The statistical report above is unaffected and was generated from the real analyzed dataset.",
            styles["body"],
        ))


def _recommendations(story: list[Any], analysis: dict[str, Any], styles: dict) -> None:
    recommendations = _build_recommendations(analysis)
    for item in recommendations:
        story.append(Paragraph(_esc("• " + item), styles["bullet"]))


def _conclusion(story: list[Any], analysis: dict[str, Any], styles: dict) -> None:
    meta = analysis.get("metadata", {})
    quality = analysis.get("quality", {})
    rows = meta.get("row_count", 0)
    cols = meta.get("column_count", 0)
    score = quality.get("health_score", 0)
    text = (
        f"This dataset of {rows:,} rows and {cols:,} columns was analyzed using a deterministic "
        f"statistical pipeline. Its overall data quality score is {score}/100. "
    )
    if score >= 85:
        text += "The data is in strong shape and well suited for further analysis and reporting. "
    elif score >= 60:
        text += "The data is usable, but addressing the flagged quality issues would improve reliability. "
    else:
        text += "The data requires cleaning before it should be used for decision-making. "
    text += "All figures in this report were computed directly from the analyzed dataset."
    story.append(Paragraph(_esc(text), styles["body"]))


# --------------------------------------------------------------------------- #
# Deterministic, data-driven recommendations
# --------------------------------------------------------------------------- #
def _build_recommendations(analysis: dict[str, Any]) -> list[str]:
    recommendations: list[str] = []
    quality = analysis.get("quality", {})
    stats = analysis.get("statistics", {})
    semantics = analysis.get("semantics", {})
    correlations = analysis.get("correlations", [])
    numeric = stats.get("numeric", {})

    total_missing = quality.get("total_missing", 0)
    if total_missing:
        recommendations.append(
            f"Handle the {total_missing:,} missing values ({quality.get('missing_pct', 0)}% of cells). "
            "Fill, drop, or impute them consistently before further modeling."
        )

    duplicates = quality.get("duplicate_rows", 0)
    if duplicates:
        recommendations.append(
            f"Remove or investigate the {duplicates:,} duplicate rows ({quality.get('dup_pct', 0)}% of rows) "
            "to avoid over-weighting repeated records."
        )

    if quality.get("health_score", 0) < 70:
        recommendations.append(
            "Improve overall data quality — completeness, consistency and uniqueness — to raise the "
            f"health score from {quality.get('health_score', 0)}/100."
        )

    outlier_cols = [name for name, s in numeric.items() if s.get("outliers", 0) > 0]
    if outlier_cols:
        recommendations.append(
            "Review potential outliers in: " + ", ".join(outlier_cols[:5]) +
            ". Confirm they are genuine values rather than data-entry errors."
        )

    for pair in correlations[:3]:
        a, b, r = pair[0], pair[1], pair[2]
        strength = "strong" if abs(r) >= 0.7 else "moderate"
        direction = "positive" if r > 0 else "negative"
        recommendations.append(
            f"Leverage the {strength} {direction} relationship between '{a}' and '{b}' "
            f"(r = {r:+.2f}) when planning features, budgets, or forecasts."
        )

    revenue_col = semantics.get("revenue")
    if revenue_col and revenue_col in numeric:
        r = numeric[revenue_col]
        recommendations.append(
            f"Focus business decisions on '{revenue_col}', which totals {_fmt(r.get('sum'))} "
            f"across {r.get('count', 0):,} non-empty rows."
        )

    category_col = semantics.get("category")
    if category_col and category_col in stats.get("categorical", {}):
        c = stats["categorical"][category_col]
        if c.get("mode") is not None:
            recommendations.append(
                f"Explore the dominant value '{c.get('mode')}' in '{category_col}' "
                f"({c.get('mode_pct', 0)}% of non-empty values) for targeted analysis."
            )

    date_col = semantics.get("date")
    if date_col and date_col in stats.get("date", {}):
        d = stats["date"][date_col]
        if d.get("min") and d.get("max"):
            recommendations.append(
                f"Use the time dimension of '{date_col}' (from {(d['min'])[:10]} to {(d['max'])[:10]}) "
                "to detect seasonal or trend patterns."
            )

    if not recommendations:
        recommendations.append(
            "Continue monitoring this dataset. No critical quality issues or strong patterns were detected, "
            "so periodic re-analysis is recommended as more data arrives."
        )

    return recommendations


def _chunk_text(text: str, chunk_size: int) -> list[str]:
    if len(text) <= chunk_size:
        return [text]
    chunks: list[str] = []
    while text:
        chunks.append(text[:chunk_size])
        text = text[chunk_size:]
    return chunks


# --------------------------------------------------------------------------- #
# Shared table helper
# --------------------------------------------------------------------------- #
class SimpleTemplate(SimpleDocTemplate):
    """SimpleDocTemplate with consistent margins."""

    def __init__(self, buffer: io.BytesIO, pagesize: Any) -> None:
        super().__init__(
            buffer, pagesize=pagesize,
            leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
        )


def _table(story: list[Any], rows: list[list[str]], styles: dict, header: bool = True) -> None:
    if not rows:
        return
    table = Table(rows, repeatRows=1 if header else 0, colWidths=None)
    style: list[Any] = [
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cccccc")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.white, LIGHT]),
    ]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), BRAND))
        style.append(("TEXTCOLOR", (0, 0), (-1, 0), colors.white))
        style.append(("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"))
    table.setStyle(TableStyle(style))
    story.append(table)


# --------------------------------------------------------------------------- #
# JSON
# --------------------------------------------------------------------------- #
def build_json(dataset: dict[str, Any], analysis: dict[str, Any], ai_analysis: str | None = None) -> bytes:
    """Return a JSON report payload as bytes."""
    report = {
        "report": "AI CSV Analyzer",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": dataset,
        "analysis": {
            "metadata": analysis.get("metadata"),
            "quality": analysis.get("quality"),
            "statistics": analysis.get("statistics"),
            "kpis": analysis.get("kpis"),
            "correlations": analysis.get("correlations"),
            "semantics": analysis.get("semantics"),
            "insights": analysis.get("insights"),
        },
    }
    if ai_analysis:
        report["analysis"]["ai_analysis"] = ai_analysis
    return json.dumps(report, indent=2, default=str).encode("utf-8")


# --------------------------------------------------------------------------- #
# CSV summary
# --------------------------------------------------------------------------- #
def build_csv_summary(analysis: dict[str, Any]) -> bytes:
    """Return a CSV summary of column statistics as bytes."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["column", "inferred_type", "currency_code", "count", "missing", "unique", "mean", "median", "std", "min", "max", "sum"])

    def safe_cell(value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.lstrip("\ufeff \t\r\n\v\f")
            if stripped.startswith(("=", "+", "-", "@")):
                return "'" + value
        return value

    for column in analysis.get("columns", []):
        stats = column.get("stats") or {}
        row = [
            safe_cell(column.get("name")),
            safe_cell(column.get("inferred_type")),
            (analysis.get("metadata") or {}).get("currency_by_column", {}).get(column.get("name")) or "",
            stats.get("count", ""),
            stats.get("missing", ""),
            column.get("unique_count", ""),
            stats.get("mean", ""),
            stats.get("median", ""),
            stats.get("std", ""),
            stats.get("min", ""),
            stats.get("max", ""),
            stats.get("sum", ""),
        ]
        writer.writerow([safe_cell(value) for value in row])
    return output.getvalue().encode("utf-8")
