from __future__ import annotations


def _register_user(client, full_name: str, username: str, email: str) -> dict:
    response = client.post("/api/auth/register", json={
        "full_name": full_name,
        "username": username,
        "email": email,
        "password": "secret123",
        "confirm_password": "secret123",
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_admin_user_details_returns_unique_csv_filenames_for_selected_user(client):
    first = _register_user(client, "CSV Example One", "csv_example_one", "csv-one@example.com")
    second = _register_user(client, "CSV Example Two", "csv_example_two", "csv-two@example.com")

    for filename in ("older.csv", "newer.csv", "older.csv"):
        upload = client.post(
            "/api/datasets/upload",
            files={"file": (filename, b"Category,Amount\nA,10\n", "text/csv")},
            headers={"Authorization": f"Bearer {first['token']}"},
        )
        assert upload.status_code == 200, upload.text

    admin = client.post("/api/auth/admin/login", json={
        "identifier": "admin@tests.local",
        "password": "test-admin-password-123",
    })
    assert admin.status_code == 200, admin.text
    headers = {"Authorization": f"Bearer {admin.json()['token']}"}

    first_details = client.get(f"/api/admin/users/{first['user']['id']}", headers=headers)
    assert first_details.status_code == 200
    assert [item["original_filename"] for item in first_details.json()["data"]["csv_files"]] == [
        "older.csv",
        "newer.csv",
    ]

    second_details = client.get(f"/api/admin/users/{second['user']['id']}", headers=headers)
    assert second_details.status_code == 200
    assert second_details.json()["data"]["csv_files"] == []
