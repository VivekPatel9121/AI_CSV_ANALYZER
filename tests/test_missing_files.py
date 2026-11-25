from __future__ import annotations

from pathlib import Path

from backend.database.database import SessionLocal
from backend.database.models import Dataset


def test_missing_dataset_file_returns_404(client):
    upload = client.post(
        "/api/datasets/upload",
        files={"file": ("missing.csv", b"Category,Amount\nA,10\n", "text/csv")},
    )
    assert upload.status_code == 200
    dataset_id = upload.json()["dataset"]["id"]
    with SessionLocal() as db:
        source = Path(db.get(Dataset, dataset_id).file_path)
    source.unlink()

    preview = client.get(f"/api/datasets/{dataset_id}/preview")
    chart = client.post(
        f"/api/datasets/{dataset_id}/chart-data",
        json={"chart_type": "bar", "x": "Category", "value": "Amount"},
    )
    for response in (preview, chart):
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "SOURCE_FILE_MISSING"
