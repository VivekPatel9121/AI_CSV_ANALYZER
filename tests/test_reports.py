"""Tests for the report generation, persistence and download endpoints."""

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


def _upload(client, name: str = "sales.csv"):
    response = client.post(
        "/api/datasets/upload",
        files={"file": (name, _CSV, "text/csv")},
    )
    assert response.status_code == 200
    return response.json()["dataset"]["id"]


def _generate(client, dataset_id: int):
    return client.post("/api/reports/generate", json={"dataset_id": dataset_id})


def test_generate_report_returns_metadata(client):
    dataset_id = _upload(client, "sales_data.csv")
    response = _generate(client, dataset_id)
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["report_id"] > 0
    assert body["report_format"] == "pdf"
    assert body["filename"] == "AI_CSV_Analysis_Report_sales_data.pdf"
    assert body["download_url"] == f"/api/reports/download/{body['report_id']}"


def test_generated_pdf_is_not_empty(client):
    dataset_id = _upload(client)
    response = _generate(client, dataset_id)
    assert response.status_code == 200
    report_id = response.json()["report_id"]

    download = client.get(f"/api/reports/download/{report_id}")
    assert download.status_code == 200
    assert download.headers["content-type"] == "application/pdf"
    assert len(download.content) > 1000
    assert download.content[:5] == b"%PDF-"
    assert "attachment" in download.headers["content-disposition"].lower()


def test_generate_report_requires_analysis(client):
    dataset_id = _upload(client)
    from backend.database.database import SessionLocal
    from backend.database.models import Dataset

    with SessionLocal() as db:
        db.query(Dataset).filter(Dataset.id == dataset_id).one().analysis_status = "pending"
        db.commit()

    response = _generate(client, dataset_id)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "NOT_ANALYZED"


def test_generate_report_invalid_dataset_id(client):
    response = _generate(client, 999999)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"

    zero = client.post("/api/reports/generate", json={"dataset_id": 0})
    assert zero.status_code == 400
    assert zero.json()["error"]["code"] == "INVALID_DATASET"


def test_generate_report_invalid_format(client):
    dataset_id = _upload(client)
    response = client.post(
        "/api/reports/generate",
        json={"dataset_id": dataset_id, "report_format": "docx"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_FORMAT"


def test_report_history_listing(client):
    dataset_id = _upload(client)
    _generate(client, dataset_id)
    _generate(client, dataset_id)

    response = client.get("/api/reports", params={"dataset_id": dataset_id})
    assert response.status_code == 200
    reports = response.json()["reports"]
    assert len(reports) >= 2
    assert all(r["dataset_id"] == dataset_id for r in reports)
    assert all(r["download_url"].startswith("/api/reports/download/") for r in reports)


def test_download_report_not_found(client):
    response = client.get("/api/reports/download/999999")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"

    bad = client.get("/api/reports/download/0")
    assert bad.status_code == 400


def test_legacy_stream_still_works_and_is_gated(client):
    dataset_id = _upload(client)
    for fmt in ("pdf", "json", "csv"):
        response = client.post("/api/reports", params={"dataset_id": dataset_id, "report_format": fmt})
        assert response.status_code == 200
        assert len(response.content) > 0

    from backend.database.database import SessionLocal
    from backend.database.models import Dataset

    with SessionLocal() as db:
        db.query(Dataset).filter(Dataset.id == dataset_id).one().analysis_status = "pending"
        db.commit()

    blocked = client.post("/api/reports", params={"dataset_id": dataset_id, "report_format": "pdf"})
    assert blocked.status_code == 400
    assert blocked.json()["error"]["code"] == "NOT_ANALYZED"


def test_csv_summary_neutralizes_formula_headers():
    from backend.services.report_service import build_csv_summary

    payload = build_csv_summary({
        "columns": [
            {"name": "=HYPERLINK(\"https://example.invalid\")", "inferred_type": "text"},
            {"name": "  +1+1", "inferred_type": "numeric"},
        ]
    }).decode("utf-8")
    assert "'=HYPERLINK" in payload
    assert "'  +1+1" in payload
