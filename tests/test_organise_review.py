"""Reviewing copies: admin only, only groups the reviewer can open, decisions
re-checked, and the switch clears what it suggested."""

from __future__ import annotations

import uuid

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.auth import create_admin, create_session_token, create_user
from app.db.connection import get_connection

from .conftest import requires_db

POLICY = [
    "Employees get 21 days of paid leave per year. Leave must be approved by the manager.",
    "Unused leave up to five days carries forward. Sick leave needs no prior approval.",
]


@pytest.fixture(autouse=True)
def _auth_env(monkeypatch):
    monkeypatch.setenv("AUTH_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-jwt-secret-do-not-use-in-prod")
    monkeypatch.setenv("EMAIL_SENDER", "console")


@pytest.fixture
def client():
    from app.api.main import create_app

    return TestClient(create_app())


def _doc(store, org, title, chunks, *, viewers=None):
    doc = store.add_document(org, title, chunks, [[1.0] + [0.0] * 1023] * len(chunks))
    with get_connection() as conn:
        conn.execute(
            "UPDATE documents SET source_provider = 'google', doc_is_public = %s, doc_viewers = %s,"
            " source_uri = %s WHERE id = %s",
            (viewers is None, viewers, f"https://docs.google.com/document/d/{doc}", doc),
        )
    return doc


def _pair(org, a, b):
    a, b = sorted((a, b))
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO duplicate_pairs (org_id, doc_a, doc_b, verdict) VALUES (%s, %s, %s, 'duplicate')",
            (org, a, b),
        )


@requires_db
def test_review(store, org_cleanup, client):
    org = store.create_organization(f"organise-review-{uuid.uuid4().hex[:8]}")
    org_cleanup.append(org)
    tag = uuid.uuid4().hex[:8]
    admin = {"session": create_session_token(create_admin(f"admin-{tag}@example.com", org))}
    member = {"session": create_session_token(create_user(f"member-{tag}@example.com", org_id=org))}

    p1 = _doc(store, org, "Leave Policy", POLICY)
    p2 = _doc(store, org, "Copy of Leave Policy", [POLICY[0].replace("21", "18"), POLICY[1]])
    # Private copies the admin cannot open: a count, never a title.
    q1 = _doc(store, org, "Finance budget", POLICY, viewers=["cfo@example.com", "fin@example.com"])
    q2 = _doc(store, org, "Finance budget (old)", POLICY, viewers=["cfo@example.com", "fin@example.com"])
    _pair(org, p1, p2)
    _pair(org, q1, q2)

    assert client.get("/admin/organise", cookies=member).status_code == 403
    assert client.get("/admin/organise", cookies=admin).json()["groups"] == []  # off: nothing shown

    assert client.put("/admin/organise", json={"enabled": True}, cookies=admin).json()["enabled"]
    page = client.get("/admin/organise", cookies=admin).json()
    assert page["hidden"] == 1
    [group] = page["groups"]
    assert {d["id"] for d in group["documents"]} == {p1, p2}
    assert "Finance" not in str(page)
    assert group["pairs"][0]["changed"]  # 21 vs 18 days is shown

    bell = client.get("/notifications", cookies=admin).json()
    assert any(i["kind"] == "duplicates" and i["title"].startswith("2 groups") for i in bell["items"])

    # Deciding on documents you cannot open is refused, like a missing group.
    assert client.post("/admin/organise/dismiss", json={"documents": [q1, q2]},
                       cookies=admin).status_code == 404
    assert client.post("/admin/organise/keep", json={"documents": [p1, p2], "keep": q1},
                       cookies=admin).status_code == 404
    assert client.post("/admin/organise/keep", json={"documents": [p1, p2], "keep": p1},
                       cookies=admin).json() == {"decided": 1}
    assert client.get("/admin/organise", cookies=admin).json()["groups"] == []

    # Off: the open suggestion goes, the decision stays.
    client.put("/admin/organise", json={"enabled": False}, cookies=admin)
    with get_connection() as conn:
        rows = conn.execute("SELECT status, kept_doc::text FROM duplicate_pairs WHERE org_id = %s",
                            (org,)).fetchall()
    assert rows == [("resolved", p1)]
