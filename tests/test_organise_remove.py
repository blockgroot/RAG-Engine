"""Moving an approved document to Trash: only a replaced copy / old version or a
side of a conflict the reviewer can open, never the kept one; the tool's "no"
changes nothing in Handbook; a "yes" deletes the document's rows and chunks."""

from __future__ import annotations

import uuid

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.auth import create_admin, create_session_token, create_user
from app.db.connection import get_connection
from app.organise import remove

from .conftest import requires_db


@pytest.fixture(autouse=True)
def _auth_env(monkeypatch):
    monkeypatch.setenv("AUTH_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-jwt-secret-do-not-use-in-prod")
    monkeypatch.setenv("EMAIL_SENDER", "console")


def _doc(store, org, key, *, provider="google", viewers=None):
    doc = store.add_document(org, key, [f"{key} text"], [[1.0] + [0.0] * 1023])
    with get_connection() as conn:
        conn.execute(
            "UPDATE documents SET source_provider = %s, source_external_id = %s, doc_is_public = %s,"
            " doc_viewers = %s WHERE id = %s",
            (provider, f"file-{key}", viewers is None, viewers, doc),
        )
    return doc


def _pair(org, a, b, verdict, status="open", kept=None):
    a, b = sorted((a, b))
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO duplicate_pairs (org_id, doc_a, doc_b, verdict, status, kept_doc)"
            " VALUES (%s, %s, %s, %s, %s, %s)", (org, a, b, verdict, status, kept))


def _exists(org, doc):
    with get_connection(org_id=org) as conn:
        return (conn.execute("SELECT count(*) FROM documents WHERE id = %s", (doc,)).fetchone()[0],
                conn.execute("SELECT count(*) FROM chunks WHERE org_id = %s AND document_id = %s",
                             (org, doc)).fetchone()[0])


@requires_db
def test_remove(store, org_cleanup, monkeypatch):
    from app.api.main import create_app

    client = TestClient(create_app())
    org = store.create_organization(f"organise-remove-{uuid.uuid4().hex[:8]}")
    org_cleanup.append(org)
    tag = uuid.uuid4().hex[:8]
    admin = {"session": create_session_token(create_admin(f"admin-{tag}@example.com", org))}
    member = {"session": create_session_token(create_user(f"member-{tag}@example.com", org_id=org))}

    kept, copy = _doc(store, org, "kept"), _doc(store, org, "copy")
    _pair(org, kept, copy, "duplicate", "resolved", kept)
    c1, c2 = _doc(store, org, "c1"), _doc(store, org, "c2")
    _pair(org, c1, c2, "conflict")
    o1, o2 = _doc(store, org, "o1"), _doc(store, org, "o2")
    _pair(org, o1, o2, "duplicate")  # undecided copy
    p1 = _doc(store, org, "p1")
    p2 = _doc(store, org, "p2", viewers=["cfo@example.com", "hr@example.com"])
    _pair(org, p1, p2, "conflict")  # one side the admin cannot open
    n1, n2 = _doc(store, org, "n1"), _doc(store, org, "n2", provider="notion")
    _pair(org, n1, n2, "duplicate", "resolved", n1)

    post = lambda doc, ck=admin: client.post("/admin/organise/remove", json={"document": doc}, cookies=ck)

    # Not connected to Google: asked to connect, nothing changed.
    assert post(copy).json()["detail"] == "google_not_connected"
    assert _exists(org, copy) == (1, 1)

    calls = []
    monkeypatch.setattr(remove, "fresh_user_token", lambda *a: "tok")
    drive = {"status": 200}

    def fake_patch(url, **kw):
        calls.append((url.rsplit("/", 1)[1], kw["json"]))
        return httpx.Response(drive["status"], json={"id": "x", "trashed": drive["status"] == 200},
                              request=httpx.Request("PATCH", url))

    monkeypatch.setattr(remove.httpx, "patch", fake_patch)

    # Never the kept one, an undecided copy, a hidden conflict, or by a member.
    assert post(kept).status_code == 404
    assert post(o1).status_code == 404
    assert post(p1).status_code == 404
    assert post(copy, member).status_code == 403
    assert calls == []

    # Drive says no: said, and Handbook keeps the document.
    drive["status"] = 403
    r = post(copy)
    assert r.status_code == 409 and "owner" in r.json()["detail"]
    assert _exists(org, copy) == (1, 1)

    # Yes: trashed as the reviewer (Trash, not a delete), then gone from Handbook.
    drive["status"] = 200
    assert post(copy).json() == {"removed": True, "title": "copy"}
    assert calls[-1] == ("file-copy", {"trashed": True})
    assert _exists(org, copy) == (0, 0)
    assert _exists(org, kept) == (1, 1)

    # A side of a conflict the reviewer picked.
    assert post(c2).json()["removed"]
    assert _exists(org, c2) == (0, 0) and _exists(org, c1) == (1, 1)

    # A Notion page: its own sign-in, then Notion's Trash (``archived``), then gone here.
    monkeypatch.setattr(remove, "fresh_user_token", lambda o, u, provider: (
        "tok" if provider == remove.GOOGLE else (_ for _ in ()).throw(remove.ConfigurationError("no"))))
    assert post(n2).json()["detail"] == "notion_not_connected"
    monkeypatch.setattr(remove, "fresh_user_token", lambda *a: "ntok")
    notion = {"status": 404}

    def notion_patch(url, **kw):
        if "api.notion.com" not in url:
            return fake_patch(url, **kw)
        calls.append((url.rsplit("/", 1)[1], kw["json"], kw["headers"]["Authorization"]))
        return httpx.Response(notion["status"], json={"archived": notion["status"] == 200},
                              request=httpx.Request("PATCH", url))

    monkeypatch.setattr(remove.httpx, "patch", notion_patch)
    r = post(n2)  # not shared with Handbook at sign-in
    assert r.status_code == 409 and "share it with Handbook" in r.json()["detail"]
    assert _exists(org, n2) == (1, 1)
    notion["status"] = 200
    assert post(n2).json()["removed"]
    assert calls[-1] == ("file-n2", {"archived": True}, "Bearer ntok")
    assert _exists(org, n2) == (0, 0) and _exists(org, n1) == (1, 1)


@requires_db
def test_notion_sign_in_only_for_a_connected_workspace(store, org_cleanup, monkeypatch):
    from app.auth.base import OAuthTokens
    from app.auth.oauth_state import create_state
    from app.auth.user_connections import get_user_token

    org = store.create_organization(f"organise-remove-n-{uuid.uuid4().hex[:8]}")
    org_cleanup.append(org)
    user = create_admin(f"admin-{uuid.uuid4().hex[:8]}@example.com", org)
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO oauth_connections (org_id, provider, external_workspace_id, access_token_encrypted, needs_reauth)"
            " VALUES (%s, 'notion', 'ws-ours', 'x', true)", (org,))  # needs_reauth: never synced
    got = {"ws": "ws-other"}
    monkeypatch.setattr(remove.NotionOAuthProvider, "__init__", lambda self, *a: None)
    monkeypatch.setattr(remove.NotionOAuthProvider, "exchange_code", lambda self, code: OAuthTokens(
        access_token="ntok", refresh_token=None, expires_at=None,
        external_workspace_id=got["ws"], external_workspace_name="W"))

    with pytest.raises(remove.OAuthError):
        remove.finish_notion("code", create_state(org, remove.NOTION, None, user_id=str(user.id)))
    assert remove.connected(org, str(user.id))["notion"] is False
    got["ws"] = "ws-ours"
    remove.finish_notion("code", create_state(org, remove.NOTION, None, user_id=str(user.id)))
    assert get_user_token(org, str(user.id), remove.NOTION).access_token == "ntok"
    assert remove.connected(org, str(user.id)) == {"google": False, "notion": True}
