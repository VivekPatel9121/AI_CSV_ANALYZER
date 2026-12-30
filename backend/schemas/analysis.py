"""Pydantic schemas for analysis, statistics and AI insights endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field



class ColumnInfo(BaseModel):
    name: str
    inferred_type: str
    pandas_dtype: str
    unique_count: int
    missing_count: int
    missing_pct: float
    role: str = "feature"


class AnalysisData(BaseModel):
    dataset: dict[str, Any]
    metadata: dict[str, Any]
    columns: list[ColumnInfo]
    quality: dict[str, Any]
    statistics: dict[str, Any]
    semantics: dict[str, Any]
    kpis: list[dict[str, Any]]
    correlations: list[list[Any]]
    insights: list[dict[str, Any]]
    preview: dict[str, Any]


class ChartDataRequest(BaseModel):
    x: str | None = None
    y: str | None = None
    value: str | None = None
    chart_type: str = Field(default="bar", pattern="^(bar|line|doughnut|histogram|scatter|area)$")
    aggregate: str = Field(default="sum", pattern="^(sum|mean|count|median|min|max)$")
    limit: int = Field(default=12, ge=1, le=50)


class ChartSeries(BaseModel):
    label: str
    data: list[Any]


class ChartDataResponse(BaseModel):
    success: bool = True
    chart_type: str
    labels: list[Any]
    datasets: list[ChartSeries]
    sampled: bool = False
    note: str = ""
    currency_code: str | None = None
    x_currency_code: str | None = None


class AiInsightsRequest(BaseModel):
    dataset_id: int


class CurrencySettingsRequest(BaseModel):
    currency_by_column: dict[str, str | None]


class AiInsightsResponse(BaseModel):
    success: bool = True
    model: str
    content: str
    sections: list[dict[str, Any]]
    cached: bool = False


class AiTestResponse(BaseModel):
    success: bool = True
    model: str
    latency_ms: int
    message: str
