from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.config import settings
from backend.database.database import SessionLocal
from backend.database.models import UserSession

def test_user_registration_and_login(client):
    payload = {
        "full_name": "Alice Example",
        "username": "alice_user",
        "email": "alice@example.com",
        "password": "secret123",
        "confirm_password": "secret123",
    }
    response = client.post("/api/auth/register", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    assert body["user"]["role"] == "USER"
    duplicate = client.post("/api/auth/register", json=payload)
    assert duplicate.status_code == 409
    token = body["token"]

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "alice@example.com"

    login = client.post("/api/auth/login", json={"identifier": "alice@example.com", "password": "secret123"})
    assert login.status_code == 200
    assert login.json()["success"] is True
    invalid = client.post("/api/auth/login", json={"identifier": "alice@example.com", "password": "wrong-pass"})
    assert invalid.status_code == 401
    logout = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert logout.status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_expired_token_returns_token_expired(client):
    registered = client.post("/api/auth/register", json={
        "full_name": "Expired Token User",
        "username": "expired_token_user",
        "email": "expired_token_user@example.com",
        "password": "secret123",
        "confirm_password": "secret123",
    })
    assert registered.status_code == 200
    token = registered.json()["token"]
    with SessionLocal() as db:
        from backend.database import repositories as repo
        session = repo.get_user_session(db, token)
        assert session is not None
        session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "TOKEN_EXPIRED"


def test_legacy_password_is_rehashed_after_login(client):
    from backend.database.models import User

    salt = "legacy-salt"
    digest = hashlib.pbkdf2_hmac("sha256", b"legacy-password", salt.encode(), 100_000).hex()
    with SessionLocal() as db:
        user = User(
            full_name="Legacy Password User",
            username="legacy_password_user",
            email="legacy_password_user@example.com",
            password_hash=f"{salt}:{digest}",
            role="USER",
            status="ACTIVE",
        )
        db.add(user)
        db.commit()
        user_id = user.id

    login = client.post("/api/auth/login", json={"identifier": "legacy_password_user", "password": "legacy-password"})
    assert login.status_code == 200
    with SessionLocal() as db:
        upgraded = db.get(User, user_id).password_hash
    assert upgraded.startswith("pbkdf2_sha256$600000$")


def test_registration_rejects_passwords_over_128_characters(client):
    password = "p" * 129
    response = client.post("/api/auth/register", json={
        "full_name": "Long Password User",
        "username": "long_password_user",
        "email": "long_password_user@example.com",
        "password": password,
        "confirm_password": password,
    })
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "PASSWORD_TOO_LONG"


def test_registered_session_token_is_hashed_in_database(client):
    from backend.database.models import UserSession

    registered = client.post("/api/auth/register", json={
        "full_name": "Hashed Token User",
        "username": "hashed_token_user",
        "email": "hashed_token_user@example.com",
        "password": "secret123",
        "confirm_password": "secret123",
    })
    assert registered.status_code == 200
    token = registered.json()["token"]
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with SessionLocal() as db:
        stored = db.query(UserSession).filter(UserSession.token == token_hash).one()
        assert stored.token != token
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_admin_dashboard_and_user_management(client):
    admin_login = client.post(
        "/api/auth/admin/login",
        json={"identifier": "admin@tests.local", "password": "test-admin-password-123"},
    )
    assert admin_login.status_code == 200, admin_login.text
    token = admin_login.json()["token"]

    dashboard = client.get("/api/admin/dashboard", headers={"Authorization": f"Bearer {token}"})
    assert dashboard.status_code == 200
    body = dashboard.json()["data"]
    assert body["total_users"] >= 1
    assert body["total_admin_accounts"] >= 1

    new_user = client.post("/api/auth/register", json={
        "full_name": "Manage Example",
        "username": "manage_example",
        "email": "manage@example.com",
        "password": "secret123",
        "confirm_password": "secret123",
    })
    assert new_user.status_code == 200
    user_id = new_user.json()["user"]["id"]

    users = client.get("/api/admin/users", headers={"Authorization": f"Bearer {token}"})
    assert users.status_code == 200
    assert users.json()["data"]
    search = client.get("/api/admin/users", params={"search": "manage_example"}, headers={"Authorization": f"Bearer {token}"})
    assert [user["id"] for user in search.json()["data"]] == [user_id]
    details = client.get(f"/api/admin/users/{user_id}", headers={"Authorization": f"Bearer {token}"})
    assert details.status_code == 200
    assert details.json()["data"]["email"] == "manage@example.com"
    disabled = client.post(f"/api/admin/users/{user_id}/disable", headers={"Authorization": f"Bearer {token}"})
    assert disabled.status_code == 200
    assert disabled.json()["data"]["status"] == "DISABLED"
    dashboard = client.get("/api/admin/dashboard", headers={"Authorization": f"Bearer {token}"})
    all_users = client.get("/api/admin/users", headers={"Authorization": f"Bearer {token}"}).json()["data"]
    assert dashboard.json()["data"]["total_disabled_users"] == sum(user["status"] == "DISABLED" for user in all_users)
    enabled = client.post(f"/api/admin/users/{user_id}/enable", headers={"Authorization": f"Bearer {token}"})
    assert enabled.status_code == 200
    assert enabled.json()["data"]["status"] == "ACTIVE"
    admin_id = next(user["id"] for user in users.json()["data"] if user["role"] == "ADMIN")
    last_admin = client.post(f"/api/admin/users/{admin_id}/disable", headers={"Authorization": f"Bearer {token}"})
    assert last_admin.status_code == 400


def test_admin_update_rejects_invalid_username_and_email(client):
    admin_login = client.post("/api/auth/admin/login", json={
        "identifier": "admin@tests.local",
        "password": "test-admin-password-123",
    })
    assert admin_login.status_code == 200
    headers = {"Authorization": f"Bearer {admin_login.json()['token']}"}
    created = client.post("/api/auth/register", json={
        "full_name": "Validation Example",
        "username": "validation_example",
        "email": "validation@example.com",
        "password": "secret123",
        "confirm_password": "secret123",
    })
    assert created.status_code == 200
    user_id = created.json()["user"]["id"]

    invalid_username = client.patch(
        f"/api/admin/users/{user_id}",
        json={"username": "bad name"},
        headers=headers,
    )
    assert invalid_username.status_code == 400
    assert invalid_username.json()["error"]["code"] == "INVALID_USERNAME"

    empty_email = client.patch(
        f"/api/admin/users/{user_id}",
        json={"email": "   "},
        headers=headers,
    )
    assert empty_email.status_code == 400
    assert empty_email.json()["error"]["code"] == "INVALID_EMAIL"


def test_cleaning_flow_works_for_auth_user(client):
    user_payload = {
        "full_name": "Clean User",
        "username": "clean_user",
        "email": "clean@example.com",
        "password": "secret123",
        "confirm_password": "secret123",
    }
    token = client.post("/api/auth/register", json=user_payload).json()["token"]

    csv = (
        "Name,Age,City\n"
        "Alice,25,Paris\n"
        "Bob,,Berlin\n"
        "Alice,25,Paris\n"
        "Charlie,40,\n"
    ).encode("utf-8")

    upload = client.post(
        "/api/cleaning/upload",
        files={"file": ("people.csv", csv, "text/csv")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert upload.status_code == 200, upload.text
    job_id = upload.json()["data"]["job_id"]
    report = upload.json()["data"]["quality_report"]
    assert report["duplicate_rows"] >= 1
    assert report["missing_by_column"]["Age"]["missing_values"] == 1
    assert report["missing_by_column"]["Name"]["missing_percentage"] == 0

    preview = client.post(
        f"/api/cleaning/{job_id}/preview",
        json={"operations": {"drop_duplicates": True, "drop_missing": {"columns": ["Name", "Age"]}}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert preview.status_code == 200
    assert preview.json()["data"]["removed_rows"] >= 2
    source_path = settings.upload_dir / f"cleaning_{job_id}.csv"
    original = source_path.read_bytes()

    apply = client.post(
        f"/api/cleaning/{job_id}/apply",
        json={"operations": {"drop_duplicates": True, "drop_missing": {"columns": ["Name", "Age"]}, "fill_missing": {"column": "City", "method": "mode"}}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert apply.status_code == 200, apply.text
    body = apply.json()["data"]
    assert body["after_row_count"] <= body["before_row_count"]
    assert source_path.read_bytes() == original

    text_conversion = client.post(
        f"/api/cleaning/{job_id}/preview",
        json={"operations": {"convert_types": {"Age": "text"}}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert text_conversion.status_code == 200, text_conversion.text
    assert text_conversion.json()["data"]["preview"][0]["Age"] == "25"

    remove_column = client.post(
        f"/api/cleaning/{job_id}/preview",
        json={"operations": {"remove_columns": ["City"]}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert remove_column.status_code == 200, remove_column.text
    assert remove_column.json()["data"]["before_column_count"] == 3
    assert remove_column.json()["data"]["after_column_count"] == 2

    zscore = client.post(
        f"/api/cleaning/{job_id}/preview",
        json={"operations": {"outliers": {"columns": ["Age"], "method": "zscore", "action": "keep"}}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert zscore.status_code == 200, zscore.text

    download = client.get(f"/api/cleaning/{job_id}/download", headers={"Authorization": f"Bearer {token}"})
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("text/csv")

    first_analysis = client.post(f"/api/cleaning/{job_id}/analyze", headers={"Authorization": f"Bearer {token}"})
    second_analysis = client.post(f"/api/cleaning/{job_id}/analyze", headers={"Authorization": f"Bearer {token}"})
    assert first_analysis.status_code == 200, first_analysis.text
    assert second_analysis.status_code == 200, second_analysis.text
    from backend.database.database import SessionLocal
    from backend.database.models import Dataset
    with SessionLocal() as db:
        first_dataset = db.get(Dataset, first_analysis.json()["data"]["dataset_id"])
        second_dataset = db.get(Dataset, second_analysis.json()["data"]["dataset_id"])
        first_path = Path(first_dataset.file_path)
        second_path = Path(second_dataset.file_path)
    assert first_path != second_path
    assert first_path.is_file() and second_path.is_file()
    assert client.delete(f"/api/datasets/{first_analysis.json()['data']['dataset_id']}").status_code == 200
    assert not first_path.exists()
    assert second_path.is_file()


def test_guest_cleaning_is_private_and_purged_on_logout(client):
    first_guest = client.post("/api/auth/guest", json={})
    assert first_guest.status_code == 200
    first = first_guest.json()
    assert first["user"]["is_guest"] is True
    first_headers = {"Authorization": f"Bearer {first['token']}"}

    uploaded = client.post(
        "/api/cleaning/upload",
        files={"file": ("guest-data.csv", b"Score,City\n10, Paris \n,Paris\n", "text/csv")},
        headers=first_headers,
    )
    assert uploaded.status_code == 200, uploaded.text
    job_id = uploaded.json()["data"]["job_id"]
    assert uploaded.json()["data"]["quality_report"]["missing_by_column"]["Score"]["unique_values"] == 1

    second_guest = client.post("/api/auth/guest", json={}).json()
    second_headers = {"Authorization": f"Bearer {second_guest['token']}"}
    assert client.get(f"/api/cleaning/{job_id}", headers=second_headers).status_code == 404

    preview = client.post(
        f"/api/cleaning/{job_id}/preview",
        json={"operations": {"fill_missing": {"column": "Score", "method": "zero"}, "trim_whitespace": True}},
        headers=first_headers,
    )
    assert preview.status_code == 200, preview.text
    applied = client.post(
        f"/api/cleaning/{job_id}/apply",
        json={"operations": {"fill_missing": {"column": "Score", "method": "zero"}}},
        headers=first_headers,
    )
    assert applied.status_code == 200, applied.text
    assert client.get(f"/api/cleaning/{job_id}/download", headers=first_headers).status_code == 200

    source_path = settings.upload_dir / f"cleaning_{job_id}.csv"
    cleaned_path = settings.upload_dir / f"cleaned_{job_id}.csv"
    assert source_path.exists() and cleaned_path.exists()
    assert client.get("/api/auth/profile", headers=first_headers).status_code == 403
    assert client.post("/api/auth/logout", headers=first_headers).status_code == 200
    assert not source_path.exists() and not cleaned_path.exists()
    assert client.get("/api/auth/me", headers=first_headers).status_code == 401

    client.post("/api/auth/logout", headers=second_headers)


def test_cleaning_analyze_failure_removes_dataset_and_copy(client, monkeypatch):
    from backend.database.models import Dataset
    from backend.services.csv_analyzer import CsvAnalysisError

    registered = client.post("/api/auth/register", json={
        "full_name": "Analyze Failure User",
        "username": "analyze_failure_user",
        "email": "analyze_failure_user@example.com",
        "password": "secret123",
        "confirm_password": "secret123",
    })
    headers = {"Authorization": f"Bearer {registered.json()['token']}"}
    uploaded = client.post(
        "/api/cleaning/upload",
        files={"file": ("failure.csv", b"Name,Value\nA,1\n", "text/csv")},
        headers=headers,
    )
    job_id = uploaded.json()["data"]["job_id"]
    applied = client.post(f"/api/cleaning/{job_id}/apply", json={}, headers=headers)
    assert applied.status_code == 200
    files_before = set(settings.upload_dir.iterdir())

    def fail_analysis(_db, _dataset):
        raise CsvAnalysisError("ANALYSIS_FAILED", "Could not analyze this cleaned file.")

    monkeypatch.setattr("backend.api.datasets.run_analysis_pipeline", fail_analysis)
    response = client.post(f"/api/cleaning/{job_id}/analyze", headers=headers)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ANALYSIS_FAILED"
    assert set(settings.upload_dir.iterdir()) == files_before
    with SessionLocal() as db:
        assert db.query(Dataset).filter(Dataset.owner_id == registered.json()["user"]["id"]).count() == 0


def test_local_admin_password_reset_revokes_existing_sessions(monkeypatch):
    import uuid

    import backend.admin_cli as admin_cli
    from backend.database.database import SessionLocal
    from backend.database.models import User, UserSession
    from backend.utils.auth import hash_password, verify_password

    username = "reset_" + uuid.uuid4().hex[:12]
    email = username + "@tests.local"
    with SessionLocal() as db:
        user = User(
            full_name="CLI Reset Test",
            username=username,
            email=email,
            password_hash=hash_password("initial-password"),
            role="ADMIN",
            status="ACTIVE",
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        user_id = user.id
        session = UserSession(user_id=user_id, token=uuid.uuid4().hex)
        db.add(session)
        db.commit()
        session_token = session.token

    answers = iter(["x" * 129, "x" * 129])
    monkeypatch.setattr(admin_cli.getpass, "getpass", lambda _prompt: next(answers))
    assert admin_cli.reset_admin_password(username=username, email=None) == 2

    answers = iter(["new-secure-test-password", "new-secure-test-password"])
    monkeypatch.setattr(admin_cli.getpass, "getpass", lambda _prompt: next(answers))
    assert admin_cli.reset_admin_password(username=username, email=None) == 0

    with SessionLocal() as db:
        reset_user = db.get(User, user_id)
        assert verify_password("new-secure-test-password", reset_user.password_hash)
        assert db.query(UserSession).filter(UserSession.token == session_token).count() == 0
        db.delete(reset_user)
        db.commit()


def test_authenticated_dataset_access_is_scoped_to_owner(client):
    settings.auth_required = True
    try:
        assert client.get("/api/datasets").status_code == 401
        one = {
            "full_name": "Owner One",
            "username": "owner_one",
            "email": "owner.one@example.com",
            "password": "secret123",
            "confirm_password": "secret123",
        }
        two = {
            "full_name": "Owner Two",
            "username": "owner_two",
            "email": "owner.two@example.com",
            "password": "secret123",
            "confirm_password": "secret123",
        }
        token_one = client.post("/api/auth/register", json=one).json()["token"]
        token_two = client.post("/api/auth/register", json=two).json()["token"]
        uploaded = client.post(
            "/api/datasets/upload",
            files={"file": ("owned.csv", b"Label,Value\nA,1\nB,2\n", "text/csv")},
            headers={"Authorization": f"Bearer {token_one}"},
        )
        assert uploaded.status_code == 200, uploaded.text
        dataset_id = uploaded.json()["dataset"]["id"]
        assert client.get(f"/api/datasets/{dataset_id}", headers={"Authorization": f"Bearer {token_two}"}).status_code == 404
        assert all(item["id"] != dataset_id for item in client.get("/api/datasets", headers={"Authorization": f"Bearer {token_two}"}).json()["datasets"])
        assert client.get("/api/admin/dashboard", headers={"Authorization": f"Bearer {token_one}"}).status_code == 403
    finally:
        settings.auth_required = False


def test_dataset_cleaning_uses_owned_dataset_and_preserves_source(client):
    settings.auth_required = True
    try:
        first = client.post("/api/auth/register", json={
            "full_name": "Dataset Cleaner", "username": "dataset_cleaner",
            "email": "dataset-cleaner@example.com", "password": "secret123",
            "confirm_password": "secret123",
        })
        second = client.post("/api/auth/register", json={
            "full_name": "Other Cleaner", "username": "other_cleaner",
            "email": "other-cleaner@example.com", "password": "secret123",
            "confirm_password": "secret123",
        })
        first_headers = {"Authorization": f"Bearer {first.json()['token']}"}
        second_headers = {"Authorization": f"Bearer {second.json()['token']}"}
        source_bytes = b"Name,Score,City\nA,1,Paris\nB,,\nA,1,Paris\n"
        uploaded = client.post(
            "/api/datasets/upload",
            files={"file": ("same-file.csv", source_bytes, "text/csv")},
            headers=first_headers,
        )
        assert uploaded.status_code == 200, uploaded.text
        dataset = uploaded.json()["dataset"]
        dataset_id = dataset["id"]
        source_path = settings.upload_dir / dataset["filename"]
        original_bytes = source_path.read_bytes()

        started = client.post(f"/api/cleaning/datasets/{dataset_id}", json={}, headers=first_headers)
        assert started.status_code == 200, started.text
        payload = started.json()["data"]
        job_id = payload["job_id"]
        assert payload["dataset_id"] == dataset_id
        assert payload["original_filename"] == "same-file.csv"
        assert payload["row_count"] == 3 and payload["column_count"] == 3
        assert payload["quality_report"]["duplicate_rows"] == 1
        assert payload["quality_report"]["missing_values"] == 2
        assert client.post(f"/api/cleaning/datasets/{dataset_id}", json={}, headers=second_headers).status_code == 404

        operations = {"drop_duplicates": True, "fill_missing": [{"column": "Score", "method": "zero"}, {"column": "City", "method": "unknown"}]}
        preview = client.post(f"/api/cleaning/{job_id}/preview", json={"operations": operations}, headers=first_headers)
        assert preview.status_code == 200, preview.text
        preview_data = preview.json()["data"]
        assert preview_data["before_row_count"] == 3 and preview_data["after_row_count"] == 2
        assert preview_data["after_missing_values"] == 0
        assert preview_data["modified_cells"] == 2

        applied = client.post(f"/api/cleaning/{job_id}/apply", json={"operations": operations}, headers=first_headers)
        assert applied.status_code == 200, applied.text
        assert source_path.read_bytes() == original_bytes
        downloaded = client.get(f"/api/cleaning/{job_id}/download", headers=first_headers)
        assert downloaded.status_code == 200
        assert "same-file_cleaned.csv" in downloaded.headers["content-disposition"]
        assert b"B,0.0,Unknown" in downloaded.content
        assert client.get(f"/api/cleaning/{job_id}/download", headers=second_headers).status_code == 404

        reopened = client.post(f"/api/cleaning/datasets/{dataset_id}", json={}, headers=first_headers)
        assert reopened.status_code == 200
        assert reopened.json()["data"]["job_id"] == job_id
        cleaned = reopened.json()["data"]["cleaned_result"]
        assert cleaned["row_count"] == 2
        assert cleaned["preview"][1]["Score"] == "0.0"
    finally:
        settings.auth_required = False


def test_cleaning_quality_report_flags_mixed_numeric_and_invalid_dates():
    import pandas as pd

    from backend.api.cleaning import _quality_report

    report = _quality_report(pd.DataFrame({
        "Amount": ["10", "20", "bad", "  "],
        "Start Date": ["2025-01-01", "not-a-date", "2025/03/01", ""],
        "Name": ["  Ada  ", "ADA", "Lin", "Lin"],
    }))
    assert report["possible_invalid_values"]["Amount"]["count"] == 1
    assert report["possible_invalid_values"]["Start Date"]["count"] == 1
    assert report["possible_inconsistent_values"]["Name"]["has_extra_whitespace"] is True


def test_automatic_dataset_cleaning_generates_safe_download(client):
    import io

    import pandas as pd

    settings.auth_required = True
    try:
        registered = client.post("/api/auth/register", json={
            "full_name": "Automatic Cleaner", "username": "automatic_cleaner",
            "email": "automatic-cleaner@example.com", "password": "secret123",
            "confirm_password": "secret123",
        })
        headers = {"Authorization": f"Bearer {registered.json()['token']}"}
        content = (
            "ID,Score,Category,EventDate,Empty\n"
            "1,1, A ,2025-01-01,\n"
            "2,,B,2025-01-02,\n"
            "3,bad,,not-a-date,\n"
            "4,1000,A,2025-01-04,\n"
            "4,1000,A,2025-01-04,\n"
            "5,3, C ,2025-01-05,\n"
            ",7,D,2025-01-06,\n"
            ",,,,\n"
        ).encode("utf-8")
        uploaded = client.post("/api/datasets/upload", files={"file": ("quality.csv", content, "text/csv")}, headers=headers)
        assert uploaded.status_code == 200, uploaded.text
        dataset = uploaded.json()["dataset"]
        source_path = settings.upload_dir / dataset["filename"]
        original_bytes = source_path.read_bytes()

        started = client.post(f"/api/cleaning/datasets/{dataset['id']}", json={}, headers=headers)
        assert started.status_code == 200, started.text
        job_id = started.json()["data"]["job_id"]
        generated = client.post(f"/api/cleaning/{job_id}/auto-clean", json={}, headers=headers)
        assert generated.status_code == 200, generated.text
        report = generated.json()["data"]
        assert report["original_rows"] == 8 and report["cleaned_rows"] == 7
        assert report["duplicate_rows_removed"] == 1
        assert report["empty_rows_removed"] == 0
        assert report["empty_columns_removed"] == 0
        assert report["non_missing_cells_changed"] == 0
        assert report["invalid_values_handled"] <= report["original_rows"] * report["original_columns"]
        downloaded = client.get(f"/api/cleaning/{job_id}/download", headers=headers)
        assert downloaded.status_code == 200
        assert "quality_cleaned.csv" in downloaded.headers["content-disposition"]
        cleaned = pd.read_csv(io.BytesIO(downloaded.content))
        assert list(cleaned.columns) == ["ID", "Score", "Category", "EventDate", "Empty"]
        assert len(cleaned) == 7  # only the exact duplicate row is removed
        assert cleaned.duplicated().sum() == 0
        assert cleaned.loc[cleaned["ID"].notna(), "Score"].astype(str).eq("1000").any()
        assert cleaned.loc[cleaned["ID"].isna(), "Category"].eq("D").any()
        assert cleaned["Category"].isna().sum() == 0
        assert cleaned["EventDate"].astype(str).eq("not-a-date").any()
        assert report["invalid_dates_blanked"] == 0
        assert source_path.read_bytes() == original_bytes

        other = client.post("/api/auth/register", json={
            "full_name": "Different User", "username": "different_user",
            "email": "different-user@example.com", "password": "secret123",
            "confirm_password": "secret123",
        })
        other_headers = {"Authorization": f"Bearer {other.json()['token']}"}
        assert client.get(f"/api/cleaning/{job_id}/download", headers=other_headers).status_code == 404
    finally:
        settings.auth_required = False


def test_auto_clean_selected_dataset_generates_separate_csv_and_report(client):
    import io

    import pandas as pd

    settings.auth_required = True
    try:
        registered = client.post("/api/auth/register", json={
            "full_name": "Auto Cleaner", "username": "auto_cleaner",
            "email": "auto-cleaner@example.com", "password": "secret123",
            "confirm_password": "secret123",
        })
        headers = {"Authorization": f"Bearer {registered.json()['token']}"}
        source_bytes = (
            b"Record ID,Amount,Category,Event Date,Empty,Measure\n"
            b"1,10,Alpha,2025-01-01,,1\n"
            b"2,,alpha,not-a-date,,2\n"
            b"3,oops,  Beta   Group ,2025-03-01,,3\n"
            b"1,10,Alpha,2025-01-01,,1\n"
            b"3,oops,Beta Group,2025-03-01,,3\n"
            b",,,,,\n"
            b"5,50,Beta Group,2025-05-01,,4\n"
            b"6,100,ALPHA,2025-06-01,,1000\n"
        )
        uploaded = client.post(
            "/api/datasets/upload",
            files={"file": ("quality-data.csv", source_bytes, "text/csv")},
            headers=headers,
        )
        assert uploaded.status_code == 200, uploaded.text
        dataset = uploaded.json()["dataset"]
        source_path = settings.upload_dir / dataset["filename"]
        original_bytes = source_path.read_bytes()

        opened = client.post(f"/api/cleaning/datasets/{dataset['id']}", json={}, headers=headers)
        assert opened.status_code == 200, opened.text
        job_id = opened.json()["data"]["job_id"]
        cleaned_response = client.post(f"/api/cleaning/{job_id}/auto-clean", json={}, headers=headers)
        assert cleaned_response.status_code == 200, cleaned_response.text
        result = cleaned_response.json()["data"]
        assert result["original_filename"] == "quality-data.csv"
        assert result["cleaned_filename"] == "quality-data_cleaned.csv"
        assert result["empty_rows_removed"] == 0
        assert result["empty_columns_removed"] == 0
        assert result["duplicate_rows_removed"] == 1
        assert result["id_duplicates_sent_to_review"] == 1
        assert result["cleaned_rows"] == 6  # One exact row and one conflicting ID row are handled.
        assert result["non_missing_cells_changed"] == 0
        assert result["potential_outliers_flagged"] >= 1
        assert result["cleaned_missing_values"] == 1  # The blank ID is not auto-generated.
        assert source_path.read_bytes() == original_bytes

        downloaded = client.get(f"/api/cleaning/{job_id}/download", headers=headers)
        assert downloaded.status_code == 200
        assert "quality-data_cleaned.csv" in downloaded.headers["content-disposition"]
        actual = pd.read_csv(io.BytesIO(downloaded.content))
        assert actual.columns.tolist() == ["Record ID", "Amount", "Category", "Event Date", "Empty", "Measure"]
        assert len(actual) == result["cleaned_rows"]
        assert actual["Event Date"].isna().sum() == 0
        assert not actual.drop(columns=["Record ID"]).isna().any().any()
        assert actual["Measure"].max() == 1000  # Statistical outlier is retained.
        assert client.get(f"/api/cleaning/{job_id}/download").status_code == 401

        reopened = client.post(f"/api/cleaning/datasets/{dataset['id']}", json={}, headers=headers)
        assert reopened.json()["data"]["cleaned_result"]["automatic_report"]["cleaned_rows"] == result["cleaned_rows"]
    finally:
        settings.auth_required = False


def test_guest_cannot_upload_private_dataset(client):
    settings.auth_required = True
    try:
        guest = client.post("/api/auth/guest", json={}).json()
        response = client.post(
            "/api/datasets/upload",
            files={"file": ("private.csv", b"Name\nA\n", "text/csv")},
            headers={"Authorization": f"Bearer {guest['token']}"},
        )
        assert response.status_code == 401
        assert "AUTH_REQUIRED" in response.text
    finally:
        settings.auth_required = False
