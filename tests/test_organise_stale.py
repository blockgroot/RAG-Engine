"""Possibly outdated: a lone file unedited for a year and unused in answers for
90 days is listed; age alone, a recent citation, a twin, a private file or a
"Still current" keeps it off. Only files the reviewer can open."""

from __future__ import annotations

import json
import uuid

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.auth import create_admin, create_session_token
from app.db.connection import get_connection

from .conftest import requires_db


@pytest.fixture(autouse=True)
def _auth_env(monkeypatch):
    monkeypatch.setenv("AUTH_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-jwt-secret-do-not-use-in-prod")
    monkeypatch.setenv("EMAIL_SENDER", "console")


@pytest.fixture
def client():
    from app.api.main import create_app

    return TestClient(create_app())


def _doc(store, org, title, *, edited_days=500, held_days=200, viewers=None, provider="google"):
    doc = store.add_document(org, title, [f"{title} text."], [[1.0] + [0.0] * 1023])
    with get_connection() as conn:
        conn.execute(
            "UPDATE documents SET source_provider = %s, doc_is_public = %s, doc_viewers = %s,"
            " source_external_id = %s, source_last_modified = now() - make_interval(days => %s),"
            " created_at = now() - make_interval(days => %s) WHERE id = %s",
            (provider, viewers is None, viewers, f"f-{doc}", edited_days, held_days, doc),
        )
    return doc


@requires_db
def test_possibly_outdated(store, org_cleanup, client):
    org = store.create_organization(f"organise-stale-{uuid.uuid4().hex[:8]}")
    org_cleanup.append(org)
    tag = uuid.uuid4().hex[:8]
    admin_user = create_admin(f"admin-{tag}@example.com", org)
    admin_id = str(admin_user.id)
    admin = {"session": create_session_token(admin_user)}

    lone = _doc(store, org, "2023 Shift Plan")
    lone_notion = _doc(store, org, "Old Offsite Agenda", provider="notion", edited_days=800)
    recent = _doc(store, org, "Travel Guide", edited_days=30)            # edited this year
    cited = _doc(store, org, "Code of Conduct")                          # old but still used
    new_here = _doc(store, org, "Archive Notes", held_days=10)          # just connected
    private = _doc(store, org, "My Notes", viewers=[f"admin-{tag}@example.com"])
    hidden = _doc(store, org, "Board Minutes", viewers=["a@example.com", "b@example.com"])
    twin_a, twin_b = sorted((_doc(store, org, "Leave Policy"), _doc(store, org, "Leave Policy (old)")))
    with get_connection() as conn:
        conn.execute("INSERT INTO duplicate_pairs (org_id, doc_a, doc_b, verdict) VALUES (%s, %s, %s, 'outdated')",
                     (org, twin_a, twin_b))
        conv = conn.execute("INSERT INTO conversations (org_id, user_id) VALUES (%s, %s) RETURNING id",
                            (org, admin_id)).fetchone()[0]
        conn.execute(
            "INSERT INTO conversation_turns (conversation_id, org_id, turn_index, question, answer, cited)"
            " VALUES (%s, %s, 0, 'q', 'a', %s)",
            (conv, org, json.dumps([{"n": 1, "document_id": cited, "title": "Code of Conduct"}])),
        )

    # Off: nothing listed.
    assert client.get("/admin/organise", cookies=admin).json()["stale"] == []
    client.put("/admin/organise", json={"enabled": True}, cookies=admin)
    page = client.get("/admin/organise", cookies=admin).json()
    assert [d["id"] for d in page["stale"]] == [lone_notion, lone]  # oldest edit first
    assert "Board Minutes" not in str(page)
    for other in (recent, cited, new_here, private, hidden, twin_a):
        assert other not in str(page["stale"])

    bell = client.get("/notifications", cookies=admin).json()
    assert any(i["kind"] == "duplicates" for i in bell["items"])

    # Still current: gone for a year; refused for a file not listed (one answer).
    assert client.post("/admin/organise/still-current", json={"document": recent},
                       cookies=admin).status_code == 404
    assert client.post("/admin/organise/still-current", json={"document": hidden},
                       cookies=admin).status_code == 404
    assert client.post("/admin/organise/still-current", json={"document": lone},
                       cookies=admin).json() == {"decided": 1}
    assert [d["id"] for d in client.get("/admin/organise", cookies=admin).json()["stale"]] == [lone_notion]

    # A year later it is checked afresh.
    with get_connection() as conn:
        conn.execute("UPDATE organise_still_current SET decided_at = now() - interval '366 days'"
                     " WHERE document_id = %s", (lone,))
    assert lone in str(client.get("/admin/organise", cookies=admin).json()["stale"])

    # Move to Trash: allowed for a listed file (asks for the reviewer's own sign-in),
    # refused for one that is not listed.
    r = client.post("/admin/organise/remove", json={"document": lone}, cookies=admin)
    assert (r.status_code, r.json()["detail"]) == (409, "google_not_connected")
    assert client.post("/admin/organise/remove", json={"document": recent},
                       cookies=admin).status_code == 404
