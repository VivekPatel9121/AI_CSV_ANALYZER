"""Tests for analysis, statistics, insights and chart-data endpoints."""

from __future__ import annotations

_CSV = (
    "OrderDate,Customer,Product,Category,Region,Quantity,UnitPrice,TotalRevenue\n"
    "2024-01-05,Acme,Widget,Electronics,NA,3,10.0,30.0\n"
    "2024-01-06,Globex,Gadget,Electronics,EU,2,20.0,40.0\n"
    "2024-01-07,Initech,Widget,Electronics,NA,5,10.0,50.0\n"
    "2024-01-08,Acme,Doohickey,Accessories,AP,1,15.0,15.0\n"
    "2024-02-01,Globex,Gadget,Electronics,EU,4,20.0,80.0\n"
    "2024-02-02,Initech,Widget,Electronics,NA,,10.0,30.0\n"
).encode("utf-8")


def _make_dataset(client):
    response = client.post(
        "/api/datasets/upload",
        files={"file": ("analysis.csv", _CSV, "text/csv")},
    )
    assert response.status_code == 200
    return response.json()["dataset"]["id"]


def test_analysis_endpoint(client):
    dataset_id = _make_dataset(client)
    response = client.get(f"/api/datasets/{dataset_id}/analysis")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["metadata"]["row_count"] == 6
    assert data["metadata"]["column_count"] == 8

    types = {c["name"]: c["inferred_type"] for c in data["columns"]}
    assert types["TotalRevenue"] == "numeric"
    assert types["Quantity"] == "numeric"
    assert types["OrderDate"] == "date"
    assert types["Category"] == "categorical"

    # Semantic detection + KPIs driven by real data.
    assert data["semantics"]["revenue"] == "TotalRevenue"
    assert data["semantics"]["date"] == "OrderDate"
    kpi_labels = {k["label"]: k["value"] for k in data["kpis"]}
    assert kpi_labels["Total Rows"] == 6
    assert kpi_labels["Total Revenue"] == 245.0


def test_statistics_endpoint(client):
    dataset_id = _make_dataset(client)
    response = client.get(f"/api/datasets/{dataset_id}/statistics")
    assert response.status_code == 200
    stats = response.json()["data"]
    assert "numeric" in stats
    revenue = stats["numeric"]["TotalRevenue"]
    assert revenue["count"] == 6
    assert revenue["min"] == 15.0
    assert revenue["max"] == 80.0
    assert revenue["sum"] == 245.0


def test_insights_endpoint(client):
    dataset_id = _make_dataset(client)
    response = client.get(f"/api/datasets/{dataset_id}/insights")
    assert response.status_code == 200
    data = response.json()["data"]
    assert "insights" in data
    assert len(data["insights"]) > 0
    assert "summary" in data
    assert "6 rows" in data["summary"]


def test_rule_insights_are_deterministic(client):
    dataset_id = _make_dataset(client)
    data1 = client.get(f"/api/datasets/{dataset_id}/insights").json()["data"]
    data2 = client.get(f"/api/datasets/{dataset_id}/insights").json()["data"]
    assert data1["insights"] == data2["insights"]


def test_chart_data_bar(client):
    dataset_id = _make_dataset(client)
    response = client.post(
        f"/api/datasets/{dataset_id}/chart-data",
        json={"chart_type": "bar", "x": "Category", "value": "TotalRevenue", "aggregate": "sum"},
    )
    assert response.status_code == 200
    body = response.json()
    assert "Electronics" in body["labels"]
    assert len(body["datasets"][0]["data"]) == len(body["labels"])


def test_chart_data_mean_skips_blank_values(client):
    content = b"Category,Amount\nA,100\nA,200\nA,\n"
    response = client.post(
        "/api/datasets/upload",
        files={"file": ("mean_blanks.csv", content, "text/csv")},
    )
    assert response.status_code == 200
    dataset_id = response.json()["dataset"]["id"]

    chart = client.post(
        f"/api/datasets/{dataset_id}/chart-data",
        json={"chart_type": "bar", "x": "Category", "value": "Amount", "aggregate": "mean"},
    )
    assert chart.status_code == 200
    assert chart.json()["datasets"][0]["data"] == [150.0]


def test_chart_data_excludes_blank_categories_and_counts_valid_values(client):
    content = b"Category,Amount\nA,10\n ,20\nB,\nA,5\n"
    response = client.post(
        "/api/datasets/upload",
        files={"file": ("blank_categories.csv", content, "text/csv")},
    )
    assert response.status_code == 200
    dataset_id = response.json()["dataset"]["id"]

    counts = client.post(
        f"/api/datasets/{dataset_id}/chart-data",
        json={"chart_type": "doughnut", "x": "Category", "aggregate": "count"},
    ).json()
    assert dict(zip(counts["labels"], counts["datasets"][0]["data"])) == {"A": 2, "B": 1}


def test_chart_data_histogram(client):
    dataset_id = _make_dataset(client)
    response = client.post(
        f"/api/datasets/{dataset_id}/chart-data",
        json={"chart_type": "histogram", "value": "TotalRevenue"},
    )
    assert response.status_code == 200
    assert response.json()["chart_type"] == "histogram"


def test_chart_data_scatter(client):
    dataset_id = _make_dataset(client)
    response = client.post(
        f"/api/datasets/{dataset_id}/chart-data",
        json={"chart_type": "scatter", "x": "Quantity", "y": "TotalRevenue"},
    )
    assert response.status_code == 200
    assert len(response.json()["datasets"][0]["data"]) > 0


def test_chart_data_rejects_invalid_payload(client):
    dataset_id = _make_dataset(client)
    response = client.post(
        f"/api/datasets/{dataset_id}/chart-data",
        json={"chart_type": "not-a-chart", "aggregate": "sum"},
    )
    assert response.status_code == 422


def test_data_quality_metrics(client):
    dataset_id = _make_dataset(client)
    response = client.get(f"/api/datasets/{dataset_id}/analysis")
    quality = response.json()["data"]["quality"]
    assert "health_score" in quality
    assert quality["total_missing"] > 0  # one blank Quantity value
    assert "warnings" in quality
    assert quality["components"]["completeness"] > 0


def test_report_generation_formats(client):
    dataset_id = _make_dataset(client)
    for fmt in ("pdf", "json", "csv"):
        response = client.post("/api/reports", params={"dataset_id": dataset_id, "report_format": fmt})
        assert response.status_code == 200
        assert len(response.content) > 0

    bad = client.post("/api/reports", params={"dataset_id": dataset_id, "report_format": "docx"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "INVALID_FORMAT"
