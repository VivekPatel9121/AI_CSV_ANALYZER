"""Tests for CSV upload, validation and dataset management."""

from __future__ import annotations

from backend.config import settings


def _csv_bytes():
    content = (
        "OrderDate,Customer,Product,Category,Quantity,UnitPrice,TotalRevenue\n"
        "2024-01-05,Acme,Widget,Electronics,3,10.0,30.0\n"
        "2024-01-06,Globex,Gadget,Electronics,2,20.0,40.0\n"
        "2024-01-07,Initech,Widget,Electronics,5,10.0,50.0\n"
        "2024-02-01,Globex,Gadget,Electronics,4,20.0,80.0\n"
        "2024-02-02,Initech,Widget,Electronics,,10.0,30.0\n"
    )
    return content.encode("utf-8")


def test_upload_valid_csv(client):
    response = client.post(
        "/api/datasets/upload",
        files={"file": ("sales.csv", _csv_bytes(), "text/csv")},
    )
    assert response.status_code == 200
    dataset = response.json()["dataset"]
    assert dataset["row_count"] == 5
    assert dataset["column_count"] == 7
    assert dataset["analysis_status"] == "completed"
    assert dataset["is_demo"] is False


def test_upload_rejects_unsupported_extension(client):
    response = client.post(
        "/api/datasets/upload",
        files={"file": ("notes.txt.exe", _csv_bytes(), "application/octet-stream")},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_FILE_TYPE"


def test_upload_rejects_empty_file(client):
    response = client.post(
        "/api/datasets/upload",
        files={"file": ("empty.csv", b"", "text/csv")},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "EMPTY_FILE"


def test_upload_rejects_malformed_csv(client):
    # A file that is not really CSV (garbage bytes).
    response = client.post(
        "/api/datasets/upload",
        files={"file": ("bad.csv", b"\x00\xff\xfe malformed \x01\x02", "text/csv")},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] in {"INVALID_CSV", "EMPTY_CSV"}


def test_upload_rejects_inconsistent_csv_rows(client):
    before = len(list(settings.upload_dir.iterdir()))
    content = b"Category,Sales\nA,100\nB,150,unexpected\n"
    response = client.post(
        "/api/datasets/upload",
        files={"file": ("inconsistent.csv", content, "text/csv")},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_CSV"
    assert len(list(settings.upload_dir.iterdir())) == before


def test_upload_analyzes_complete_dashboard_data_and_keeps_latest_dataset(client):
    content = (
        "Category,Sales,Quantity\n"
        "A,100,2\n"
        "B,150,3\n"
        "A,200,4\n"
        "C,80,1\n"
        "B,120,2\n"
    ).encode("utf-8")
    uploaded = client.post(
        "/api/datasets/upload",
        files={"file": ("acceptance.csv", content, "text/csv")},
    )
    assert uploaded.status_code == 200
    first_id = uploaded.json()["dataset"]["id"]
    assert uploaded.json()["dataset"]["row_count"] == 5
    assert uploaded.json()["dataset"]["column_count"] == 3

    analysis = client.get(f"/api/datasets/{first_id}/analysis").json()["data"]
    assert analysis["metadata"]["row_count"] == 5
    assert analysis["metadata"]["column_count"] == 3
    assert analysis["statistics"]["numeric"]["Sales"]["sum"] == 650.0
    assert analysis["statistics"]["numeric"]["Quantity"]["sum"] == 12.0

    preview = client.get(f"/api/datasets/{first_id}/preview").json()
    assert preview["headers"] == ["Category", "Sales", "Quantity"]
    assert [row["cells"][0] for row in preview["rows"]] == ["A", "B", "A", "C", "B"]

    counts = client.post(
        f"/api/datasets/{first_id}/chart-data",
        json={"chart_type": "doughnut", "x": "Category", "aggregate": "count"},
    ).json()
    assert dict(zip(counts["labels"], counts["datasets"][0]["data"])) == {"A": 2, "B": 2, "C": 1}

    second = client.post(
        "/api/datasets/upload",
        files={"file": ("second_acceptance.csv", b"Group,Score\nX,7\nY,9\n", "text/csv")},
    )
    assert second.status_code == 200
    second_id = second.json()["dataset"]["id"]
    assert second.json()["dataset"]["row_count"] == 2

    malformed = client.post(
        "/api/datasets/upload",
        files={"file": ("failed_acceptance.csv", b"Group,Score\nX,7\nY,9,extra\n", "text/csv")},
    )
    assert malformed.status_code == 400
    assert client.get(f"/api/datasets/{second_id}/analysis").json()["data"]["metadata"]["row_count"] == 2
    datasets = client.get("/api/datasets").json()["datasets"]
    assert all(d["original_filename"] != "failed_acceptance.csv" for d in datasets)


def test_upload_rejects_file_too_large(client, monkeypatch):
    monkeypatch.setattr(settings, "max_upload_size_bytes", 100)
    big = b"a,b\n" + (b"1,2\n" * 100)
    response = client.post(
        "/api/datasets/upload",
        files={"file": ("big.csv", big, "text/csv")},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "FILE_TOO_LARGE"


def test_filename_sanitization_on_disk(client):
    response = client.post(
        "/api/datasets/upload",
        files={"file": ("../evil/name.csv", _csv_bytes(), "text/csv")},
    )
    assert response.status_code == 200
    dataset = response.json()["dataset"]
    assert "evil" not in dataset["filename"]
    assert dataset["filename"].endswith(".csv")


def test_demo_dataset_creation(client):
    response = client.post("/api/datasets/demo")
    assert response.status_code == 200
    dataset = response.json()["dataset"]
    assert dataset["is_demo"] is True
    assert dataset["row_count"] == 1500
    assert dataset["analysis_status"] == "completed"


def test_list_datasets(client):
    client.post("/api/datasets/upload", files={"file": ("a.csv", _csv_bytes(), "text/csv")})
    response = client.get("/api/datasets")
    assert response.status_code == 200
    datasets = response.json()["datasets"]
    assert len(datasets) >= 1


def test_get_dataset_not_found(client):
    response = client.get("/api/datasets/999999")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_delete_dataset(client):
    upload = client.post("/api/datasets/upload", files={"file": ("d.csv", _csv_bytes(), "text/csv")})
    dataset_id = upload.json()["dataset"]["id"]
    response = client.delete(f"/api/datasets/{dataset_id}")
    assert response.status_code == 200
    assert client.get(f"/api/datasets/{dataset_id}").status_code == 404


def test_preview_pagination(client):
    upload = client.post("/api/datasets/upload", files={"file": ("p.csv", _csv_bytes(), "text/csv")})
    dataset_id = upload.json()["dataset"]["id"]
    response = client.get(f"/api/datasets/{dataset_id}/preview?offset=0&limit=3")
    assert response.status_code == 200
    body = response.json()
    assert len(body["rows"]) == 3
    assert body["total_rows"] == 5
    assert body["has_more"] is True

    response2 = client.get(f"/api/datasets/{dataset_id}/preview?offset=3&limit=3")
    assert len(response2.json()["rows"]) == 2
    assert response2.json()["has_more"] is False
