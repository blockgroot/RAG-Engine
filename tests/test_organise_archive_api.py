"""Archive and Restore through the API: a decided group only, as the reviewer's
own Google sign-in, Drive copies only, recorded so Restore undoes it."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.auth import create_admin, create_session_token
from app.auth.user_connections import UserTokens, delete_user_connection, save_user_connection
from app.db.connection import get_connection
from app.organise import archive

from .conftest import requires_db
from .test_organise_archive import FakeDrive


@pytest.fixture(autouse=True)
def _auth_env(monkeypatch):
    monkeypatch.setenv("AUTH_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-jwt-secret-do-not-use-in-prod")
    monkeypatch.setenv("EMAIL_SENDER", "console")


@pytest.fixture
def client():
    from app.api.main import create_app

    return TestClient(create_app())


def _doc(store, org, title, provider, external_id):
    doc = store.add_document(org, title, ["Employees get 21 days."], [[1.0] + [0.0] * 1023])
    with get_connection() as conn:
        conn.execute(
            "UPDATE documents SET source_provider = %s, source_external_id = %s, source_uri = %s "
            "WHERE id = %s",
            (provider, external_id, f"https://example.com/{external_id}", doc),
        )
    return doc


@requires_db
def test_archive_and_restore(store, org_cleanup, client, monkeypatch):
    org = store.create_organization(f"organise-archive-{uuid.uuid4().hex[:8]}")
    org_cleanup.append(org)
    admin = create_admin(f"admin-{uuid.uuid4().hex[:8]}@example.com", org)
    cookies = {"session": create_session_token(admin)}
    kept = _doc(store, org, "Leave Policy", "google", "K1")
    old = _doc(store, org, "Copy of Leave Policy", "google", "F1")
    page = _doc(store, org, "Leave Policy (Notion)", "notion", "N1")
    loose = _doc(store, org, "Not decided", "google", "F2")
    with get_connection() as conn:
        for other in (old, page):
            a, b = sorted((kept, other))
            conn.execute(
                "INSERT INTO duplicate_pairs (org_id, doc_a, doc_b, verdict, status, kept_doc, decided_at) "
                "VALUES (%s, %s, %s, 'duplicate', 'resolved', %s, now())",
                (org, a, b, kept),
            )
        a, b = sorted((old, loose))
        conn.execute("INSERT INTO duplicate_pairs (org_id, doc_a, doc_b, verdict) VALUES (%s, %s, %s, 'duplicate')",
                     (org, a, b))
    drive = FakeDrive()
    monkeypatch.setattr(archive.httpx, "request", drive)
    group = [kept, old, page]

    # Not signed in to Google: nothing is written.
    assert client.post("/admin/organise/archive", json={"documents": group},
                       cookies=cookies).json()["detail"] == "google_not_connected"

    save_user_connection(org, str(admin.id), archive.PROVIDER, UserTokens(
        access_token="tok", external_user_id=admin.email, refresh_token="r",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1), scopes=(archive.SCOPES,)))
    body = client.get("/admin/organise", cookies=cookies).json()
    assert body["google_connected"]
    [decided] = body["decided"]
    assert decided["kept"] == kept and decided["documents"][0]["id"] == kept

    # A group nobody decided cannot be archived.
    assert client.post("/admin/organise/archive", json={"documents": [old, loose]},
                       cookies=cookies).status_code == 404

    results = {r["id"]: r for r in client.post("/admin/organise/archive", json={"documents": group},
                                               cookies=cookies).json()["results"]}
    assert results[old]["status"] == "archived"
    assert results[page]["status"] == "skipped" and "Notion" in results[page]["reason"]
    assert kept not in results
    assert drive.file["name"] == "Old – Copy of Leave Policy" and drive.file["parents"] == ["A"]
    archived = {d["id"]: d["archived_at"] for d in
                client.get("/admin/organise", cookies=cookies).json()["decided"][0]["documents"]}
    assert archived[old] and not archived[page]

    assert client.post("/admin/organise/restore", json={"document": old}, cookies=cookies).json() == {"restored": True}
    assert drive.file["name"] == "Copy of Leave Policy" and drive.file["parents"] == ["P"]
    with get_connection() as conn:
        assert conn.execute("SELECT count(*) FROM archived_copies WHERE org_id = %s", (org,)).fetchone()[0] == 0
    assert client.post("/admin/organise/restore", json={"document": old}, cookies=cookies).status_code == 404
    delete_user_connection(org, str(admin.id), archive.PROVIDER)
