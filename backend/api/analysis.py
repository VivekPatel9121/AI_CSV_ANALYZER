"""Analysis, statistics, insights, AI insight and chart-data endpoints."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from dotenv import set_key
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from backend.config import PROJECT_ROOT, settings
from backend.database import repositories as repo
from backend.database.database import get_db
from backend.schemas.analysis import (
    AiInsightsRequest,
    AiInsightsResponse,
    AiTestResponse,
    ChartDataRequest,
    ChartDataResponse,
    ChartSeries,
    CurrencySettingsRequest,
)
from backend.schemas.common import error_detail
from backend.services.ai_context import build_chat_context, insight_system_instructions
from backend.services.groq_service import GroqClient, GroqError
from backend.utils.logging import get_logger
from backend.utils.security import enforce_rate_limit, get_api_key_or_raise
from backend.utils.auth import ensure_dataset_access, require_admin

logger = get_logger("api.analysis")

router = APIRouter(prefix="/api", tags=["analysis"])

SECTION_PATTERN = re.compile(
    r"^(1\.|2\.|3\.|4\.|5\.|6\.)\s*[-:)]?\s*(.+)$", re.MULTILINE
)
SECTION_NAMES = [
    "Executive Summary",
    "Key Findings",
    "Important Trends",
    "Data Quality Concerns",
    "Business Insights",
    "Recommended Actions",
]


def _load_dataset_and_analysis(db: Session, dataset_id: int):
    try:
        dataset = repo.get_dataset(db, dataset_id)
        analysis, _record = repo.load_full_analysis(db, dataset_id)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": str(exc)}) from exc
    metadata = analysis.setdefault("metadata", {})
    if "monetary_columns" not in metadata:
        from backend.services.currency import monetary_columns
        metadata["monetary_columns"] = monetary_columns(analysis.get("semantics", {}))
    metadata.setdefault("currency_by_column", {name: None for name in metadata["monetary_columns"]})
    analysis.setdefault("dataset", {
        "id": dataset.id,
        "original_filename": dataset.original_filename,
        "row_count": dataset.row_count,
        "column_count": dataset.column_count,
        "is_demo": dataset.is_demo,
    })
    return dataset, analysis


@router.get("/datasets/{dataset_id}/analysis")
def get_analysis(
    dataset_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """Return the complete stored analysis payload for a dataset."""
    _dataset, analysis = _load_dataset_and_analysis(db, dataset_id)
    return {"success": True, "data": analysis}


@router.get("/datasets/{dataset_id}/statistics")
def get_statistics(
    dataset_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """Return stored statistics grouped by column type."""
    try:
        _analysis_record = repo.get_analysis(db, dataset_id)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": str(exc)}) from exc
    stats, _quality, _insights = repo.load_analysis_data(_analysis_record)
    return {"success": True, "data": stats}


@router.get("/datasets/{dataset_id}/insights")
def get_insights(
    dataset_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """Return stored rule-based insights for a dataset."""
    try:
        _analysis_record = repo.get_analysis(db, dataset_id)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": str(exc)}) from exc
    _stats, _quality, insights = repo.load_analysis_data(_analysis_record)
    return {"success": True, "data": insights}


@router.post("/datasets/{dataset_id}/currency")
def set_dataset_currency(
    dataset_id: int,
    body: CurrencySettingsRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    """Persist explicit currency choices in this dataset's analysis metadata."""
    dataset, analysis = _load_dataset_and_analysis(db, dataset_id)
    ensure_dataset_access(dataset, request)
    metadata = analysis.setdefault("metadata", {})
    allowed_columns = set(metadata.get("monetary_columns") or [])
    allowed_codes = {"INR", "USD", "EUR", "GBP", "AED"}
    if any(
        column not in allowed_columns or (code is not None and code not in allowed_codes)
        for column, code in body.currency_by_column.items()
    ):
        raise HTTPException(status_code=400, detail=error_detail("INVALID_CURRENCY", "Currency settings must use detected monetary columns and supported currency codes."))
    current = dict(metadata.get("currency_by_column") or {})
    current.update(body.currency_by_column)
    metadata["currency_by_column"] = current
    analysis["kpis"] = [dict(kpi, currency_code=current.get(kpi.get("column"))) if kpi.get("format") == "currency" else kpi for kpi in analysis.get("kpis", [])]
    from backend.services.insights import generate_insights
    analysis["insights"] = generate_insights(analysis)
    record = repo.get_analysis(db, dataset_id)
    record.raw = json.dumps(analysis, default=str)
    record.insights = json.dumps(analysis["insights"], default=str)
    record.summary = analysis["insights"].get("summary", record.summary)
    db.commit()
    return {"success": True, "currency_by_column": current, "insights": analysis["insights"]}


# --------------------------------------------------------------------------- #
# AI configuration status
# --------------------------------------------------------------------------- #
@router.get("/ai/status")
def ai_status(request: Request, db: Session = Depends(get_db)) -> dict:
    """Return availability publicly and configuration details only to admins."""
    role = getattr(request.state, "user_role", None)
    if role is None:
        try:
            from backend.utils.auth import get_current_user

            role = get_current_user(db, request).role
        except HTTPException:
            role = None
    data = {"configured": bool(settings.groq_api_key)}
    if role == "ADMIN":
        data.update({
            "model": settings.groq_model,
            "fallback_model": settings.groq_fallback_model,
            "masked_key": _mask_api_key(settings.groq_api_key) if settings.groq_api_key else None,
        })
    return {
        "success": True,
        "data": data,
    }


def _mask_api_key(api_key: str) -> str:
    return api_key[:3] + "..." + api_key[-4:] if len(api_key) > 7 else "*" * len(api_key)


def _persist_api_key(api_key: str | None) -> None:
    try:
        set_key(str(PROJECT_ROOT / ".env"), "GROQ_API_KEY", api_key or "", quote_mode="always")
    except Exception as exc:  # noqa: BLE001
        logger.error("Unable to persist AI key setting (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "AI_CONFIG_SAVE_FAILED", "message": "The AI key could not be saved on this server."},
        ) from None
    settings.groq_api_key = api_key or None
    os.environ["GROQ_API_KEY"] = api_key or ""


@router.put("/ai/status")
async def save_ai_key(request: Request, db: Session = Depends(get_db)) -> dict:
    require_admin(db, request)
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        payload = None
    api_key = payload.get("api_key") if isinstance(payload, dict) else None
    if not isinstance(api_key, str) or not api_key.strip() or len(api_key) > 512:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INVALID_AI_KEY", "message": "Enter a valid AI key."},
        )
    api_key = api_key.strip()
    _persist_api_key(api_key)
    return {"success": True, "data": {"configured": True, "masked_key": _mask_api_key(api_key)}}


@router.delete("/ai/status")
def remove_ai_key(request: Request, db: Session = Depends(get_db)) -> dict:
    require_admin(db, request)
    _persist_api_key(None)
    return {"success": True, "data": {"configured": False, "masked_key": None}}


# --------------------------------------------------------------------------- #
# AI test connection
# --------------------------------------------------------------------------- #
@router.post("/ai/test", response_model=AiTestResponse, dependencies=[Depends(enforce_rate_limit)])
def ai_test(
    request: Request,
    db: Session = Depends(get_db),
    x_groq_api_key: str | None = Header(default=None, alias="X-Groq-API-Key"),
) -> AiTestResponse:
    """Let an administrator verify the configured or replacement key."""
    require_admin(db, request)
    api_key = get_api_key_or_raise(x_groq_api_key)
    client = GroqClient(api_key)
    try:
        latency_ms, _message = client.test_connection()
    except GroqError as exc:
        logger.info("AI test failed: %s", exc.code)
        raise HTTPException(
            status_code=exc.status_code,
            detail=error_detail(exc.code, exc.message),
        ) from exc
    logger.info("AI test succeeded with model %s (%dms)", client.model, latency_ms)
    return AiTestResponse(model=client.model, latency_ms=latency_ms, message="Connection successful.")


# --------------------------------------------------------------------------- #
# AI insights
# --------------------------------------------------------------------------- #
@router.post("/ai/insights", response_model=AiInsightsResponse, dependencies=[Depends(enforce_rate_limit)])
def ai_insights(
    body: AiInsightsRequest,
    request: Request,
    db: Session = Depends(get_db),
    x_groq_api_key: str | None = Header(default=None, alias="X-Groq-API-Key"),
) -> AiInsightsResponse:
    """Generate AI-powered insights from a compact dataset context."""
    api_key = get_api_key_or_raise(x_groq_api_key)
    dataset_id = body.dataset_id
    if dataset_id <= 0:
        raise HTTPException(status_code=400, detail=error_detail("INVALID_DATASET", "A valid dataset_id is required."))

    dataset, analysis = _load_dataset_and_analysis(db, dataset_id)
    ensure_dataset_access(dataset, request)
    context = build_chat_context(dataset, analysis, settings.groq_max_context_tokens)
    system = insight_system_instructions()

    client = GroqClient(api_key)
    try:
        content = client.complete_with_fallback(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": "DATA CONTEXT:\n" + context},
            ],
            temperature=0.3,
            max_tokens=settings.groq_ai_insights_tokens,
        )
    except GroqError as exc:
        logger.info("AI insights failed for dataset %s: %s", dataset_id, exc.code)
        raise HTTPException(status_code=exc.status_code, detail=error_detail(exc.code, exc.message)) from exc

    sections = _parse_sections(content)
    logger.info("AI insights generated for dataset %s (%d chars)", dataset_id, len(content))

    # Persist the AI analysis back so reports can include it.
    try:
        analysis["ai_analysis"] = content
        record = repo.get_analysis(db, dataset_id)
        record.raw = json.dumps(analysis, default=str)
        db.commit()
    except Exception:  # noqa: BLE001
        logger.warning("Could not persist AI analysis for dataset %s", dataset_id)

    return AiInsightsResponse(model=client.model, content=content, sections=sections)


def _parse_sections(content: str) -> list[dict[str, Any]]:
    """Split AI output into named sections for nicer UI rendering."""
    matches = list(SECTION_PATTERN.finditer(content))
    if not matches:
        return [{"title": "Full Report", "body": content}]
    sections: list[dict[str, Any]] = []
    for idx, match in enumerate(matches):
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(content)
        title = match.group(2).strip() or SECTION_NAMES[min(idx, len(SECTION_NAMES) - 1)]
        body = content[start:end].strip()
        if body:
            sections.append({"title": title, "body": body})
    return sections


# --------------------------------------------------------------------------- #
# Chart data
# --------------------------------------------------------------------------- #
@router.post("/datasets/{dataset_id}/chart-data", response_model=ChartDataResponse)
def chart_data(
    dataset_id: int,
    payload: ChartDataRequest,
    db: Session = Depends(get_db),
) -> ChartDataResponse:
    """Build chart datasets server-side from real CSV values."""
    try:
        dataset = repo.get_dataset(db, dataset_id)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": str(exc)}) from exc

    from backend.services.csv_analyzer import CsvAnalysisError, load_csv

    try:
        load = load_csv(dataset.file_path)
    except (FileNotFoundError, OSError, CsvAnalysisError) as exc:
        raise HTTPException(status_code=404, detail={"code": "SOURCE_FILE_MISSING", "message": "The dataset source file is missing or unreadable."}) from exc
    df = load.df
    df.columns = [str(c) for c in df.columns]
    try:
        stored_analysis, _record = repo.load_full_analysis(db, dataset_id)
    except repo.NotFoundError:
        stored_analysis = {}
    currencies = (stored_analysis.get("metadata") or {}).get("currency_by_column") or {}

    chart_type = payload.chart_type
    x = payload.x
    y = payload.y
    value = payload.value
    aggregate = payload.aggregate
    limit = payload.limit

    currency_col = value or y
    result = _build_chart(df, chart_type, x, y, value, aggregate, limit, currencies.get(currency_col))
    if chart_type == "scatter":
        result.x_currency_code = currencies.get(x)
    return result


def _build_chart(df, chart_type: str, x, y, value, aggregate: str, limit: int, currency_code: str | None = None) -> ChartDataResponse:
    from backend.services.csv_analyzer import _coerce_numeric, _coerce_date, _to_python
    from backend.services.currency import format_currency

    columns = list(df.columns)

    # ---- histogram ------------------------------------------------------ #
    if chart_type == "histogram":
        col = value or x or (columns[0] if columns else None)
        if col is None or col not in df.columns:
            raise HTTPException(status_code=400, detail=error_detail("INVALID_CHART", "Choose a numeric column for a histogram."))
        series = _coerce_numeric(df[col]).dropna()
        if series.empty:
            raise HTTPException(status_code=400, detail=error_detail("NO_DATA", "The selected column has no numeric values."))
        counts, edges = __import__("numpy").histogram(series, bins=min(30, max(5, int(series.nunique() ** 0.5))))
        labels = [
            f"{format_currency(edges[i], currency_code)} - {format_currency(edges[i + 1], currency_code)}"
            if currency_code else f"{edges[i]:.2g} - {edges[i + 1]:.2g}"
            for i in range(len(counts))
        ]
        labels = [f"{edges[i]:.2g} – {edges[i+1]:.2g}" for i in range(len(counts))]
        return ChartDataResponse(
            chart_type="histogram",
            labels=[_to_python(l) for l in labels],
            datasets=[ChartSeries(label=f"{col} frequency", data=[int(c) for c in counts])],
            note=f"Distribution of {col}",
            x_currency_code=currency_code,
        )

    # ---- scatter -------------------------------------------------------- #
    if chart_type == "scatter":
        if not x or not y or x not in df.columns or y not in df.columns:
            raise HTTPException(status_code=400, detail=error_detail("INVALID_CHART", "Scatter plots need an X and a Y numeric column."))
        sx = _coerce_numeric(df[x])
        sy = _coerce_numeric(df[y])
        sample = min(2000, len(df))
        sampled = len(df) > sample
        idx = list(range(0, len(df), max(1, len(df) // sample)))[:sample]
        return ChartDataResponse(
            chart_type="scatter",
            labels=[_to_python(sx.iloc[i]) for i in idx],
            datasets=[ChartSeries(label=y, data=[_to_python(sy.iloc[i]) for i in idx])],
            sampled=sampled,
            note=f"Scatter of {y} vs {x}" + (" (sampled)" if sampled else ""),
            currency_code=currency_code,
        )

    # ---- categorical / date grouping ----------------------------------- #
    if not x or x not in df.columns:
        raise HTTPException(status_code=400, detail=error_detail("INVALID_CHART", "Choose an X axis column."))

    # Determine y/value column.
    agg_col = y or value
    group_col = x

    work = df[[group_col]].copy()
    work = work.loc[work[group_col].notna()].copy()
    work[group_col] = work[group_col].astype(str).str.strip()
    work = work.loc[work[group_col] != ""]

    if agg_col and agg_col in df.columns:
        agg_series = _coerce_numeric(df.loc[work.index, agg_col])
    else:
        agg_series = None

    if agg_series is not None:
        if aggregate == "count":
            work["_v"] = agg_series
            grouped = work.groupby(group_col, as_index=False)["_v"].count()
            label = f"Count of {agg_col}"
        else:
            work["_v"] = (agg_series.fillna(0) if aggregate == "sum" else agg_series).values
            grouped = work.groupby(group_col, as_index=False)["_v"].agg(aggregate if aggregate in {"sum", "mean", "median", "min", "max"} else "sum")
            label = f"{aggregate.title()} of {agg_col} by {group_col}"
    else:
        grouped = work.groupby(group_col, as_index=False).size().rename(columns={"size": "_v"})
        label = f"Row count by {group_col}"

    grouped = grouped.sort_values("_v", ascending=False).head(limit)

    # Date-aware ordering for line/area charts.
    if chart_type in {"line", "area"}:
        parsed = _coerce_date(pd_series(grouped[group_col]))
        if parsed.notna().sum() / max(len(parsed), 1) > 0.7:
            grouped["_sort"] = parsed
            grouped = grouped.sort_values("_sort")

    if grouped.empty:
        raise HTTPException(status_code=400, detail=error_detail("NO_DATA", "No data available for the selected chart."))

    return ChartDataResponse(
        chart_type=chart_type,
        labels=[_to_python(v) for v in grouped[group_col].tolist()],
        datasets=[ChartSeries(label=label, data=[_to_python(v) for v in grouped["_v"].tolist()])],
        note=label,
        currency_code=currency_code if aggregate != "count" else None,
    )


def pd_series(values) -> Any:
    """Create a pandas Series from an iterable."""
    import pandas as pd
    return pd.Series(values)
