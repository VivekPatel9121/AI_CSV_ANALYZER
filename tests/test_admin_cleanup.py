from __future__ import annotations

from backend.database.database import SessionLocal
from backend.database.models import Dataset


def test_admin_delete_user_removes_datasets_and_files(client):
    user_response = client.post("/api/auth/register", json={
        "full_name": "Cleanup Example",
        "username": "cleanup_example",
        "email": "cleanup@example.com",
        "password": "secret123",
        "confirm_password": "secret123",
    })
    assert user_response.status_code == 200
    user_id = user_response.json()["user"]["id"]
    token = user_response.json()["token"]

    upload = client.post(
        "/api/datasets/upload",
        files={"file": ("cleanup.csv", b"Category,Amount\nA,10\n", "text/csv")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert upload.status_code == 200
    dataset_id = upload.json()["dataset"]["id"]
    with SessionLocal() as db:
        dataset = db.get(Dataset, dataset_id)
        upload_path = __import__("pathlib").Path(dataset.file_path)
    assert upload_path.is_file()

    admin = client.post("/api/auth/admin/login", json={
        "identifier": "admin@tests.local",
        "password": "test-admin-password-123",
    })
    assert admin.status_code == 200
    deleted = client.delete(
        f"/api/admin/users/{user_id}",
        headers={"Authorization": f"Bearer {admin.json()['token']}"},
    )
    assert deleted.status_code == 200
    assert not upload_path.exists()
    with SessionLocal() as db:
        assert db.get(Dataset, dataset_id) is None
