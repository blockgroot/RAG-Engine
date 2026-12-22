"""Cleanup asks a file's owner first (docs/cleanup-issues.md): an item whose
files all have one owner who is a member goes to that owner; no owner, owners
who differ, or an owner who left goes to the admin, and so does an owner's item
after 14 days. A conflict between two owners' files tells each about their own
side only, never the other file. A file removed from Handbook only is skipped by sync."""

from __future__ import annotations

import json

import uuid

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app.auth import create_admin, create_session_token
from app.auth.users import create_user
from app.db.connection import get_connection
from app.organise import owners, review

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


def test_drive_owner_is_read_from_the_file():
    from app.sources.google_drive import _file_meta

    meta = _file_meta({"lastModifyingUser": {"emailAddress": "e@x.com"},
                       "owners": [{"emailAddress": "Owner@X.com", "permissionId": "7"}]})
    assert owners.owner_email("google", meta) == "owner@x.com"
    assert owners.owner_email("google", _file_meta({"lastModifyingUser": {}})) is None  # shared drive
    assert owners.owner_email("notion", {"people": [{"role": "creator", "email": "c@x.com"}]}) == "c@x.com"


def _doc(store, org, title, owner, *, provider="google", stale=False, text=None):
    doc = store.add_document(org, title, [text or f"{title} text."], [[1.0] + [0.0] * 1023])
    role = "owner" if provider == "google" else "creator"
    meta = {"people": [{"key": f"email:{owner}", "provider": provider, "role": role, "email": owner}]} if owner else None
    with get_connection() as conn:
        conn.execute(
            "UPDATE documents SET source_provider = %s, doc_is_public = TRUE, source_external_id = %s,"
            " source_meta = %s, source_last_modified = now() - make_interval(days => %s),"
            " created_at = now() - interval '200 days' WHERE id = %s",
            (provider, f"f-{doc}", Jsonb(meta) if meta else None, 500 if stale else 5, doc),
        )
    return doc


def _pair(org, a, b, verdict):
    a, b = sorted((a, b))
    with get_connection() as conn:
        conn.execute("INSERT INTO duplicate_pairs (org_id, doc_a, doc_b, verdict) VALUES (%s, %s, %s, %s)",
                     (org, a, b, verdict))


@requires_db
def test_owner_first_admin_as_fallback(store, org_cleanup, client):
    org = store.create_organization(f"organise-owners-{uuid.uuid4().hex[:8]}")
    org_cleanup.append(org)
    tag = uuid.uuid4().hex[:8]
    admin = {"session": create_session_token(create_admin(f"admin-{tag}@example.com", org))}
    rahul_email, priya_email = f"rahul-{tag}@example.com", f"priya-{tag}@example.com"
    rahul_user = create_user(rahul_email, org_id=org)
    rahul = {"session": create_session_token(rahul_user)}
    priya = {"session": create_session_token(create_user(priya_email, org_id=org))}

    mine_stale = _doc(store, org, "2023 Shift Plan", rahul_email, stale=True)
    left_stale = _doc(store, org, "Old Offsite Agenda", f"left-{tag}@example.com", stale=True)
    c1, c2 = _doc(store, org, "Leave Policy", rahul_email), _doc(store, org, "Leave Policy copy", rahul_email)
    d1, d2 = _doc(store, org, "Travel Guide", rahul_email), _doc(store, org, "Travel Guide copy", priya_email)
    says = lambda n: f"Every employee gets {n} days of paid leave each calendar year."  # noqa: E731
    e1, e2 = (_doc(store, org, "Bonus A", rahul_email, text=says(21)),
              _doc(store, org, "Bonus B", rahul_email, text=says(18)))
    f1, f2 = (_doc(store, org, "Rahul's Leave FAQ", rahul_email, text=says(20)),
              _doc(store, org, "Priya's Secret Leave Notes", priya_email, text=says(25)))
    g1, g2 = (_doc(store, org, "Rahul's Old FAQ", rahul_email, text=says(30)),
              _doc(store, org, "Left Notes", f"left-{tag}@example.com", text=says(12)))
    o1, o2 = _doc(store, org, "Holidays 2025", None), _doc(store, org, "Holidays 2026", None)  # shared drive
    _pair(org, c1, c2, "duplicate")
    _pair(org, d1, d2, "duplicate")   # two owners: the admin's
    _pair(org, e1, e2, "conflict")    # one owner: his to decide
    _pair(org, f1, f2, "conflict")    # two owners: each told about their own side
    # Stored as the weekly run judged them, [doc_a's line, doc_b's line]: each owner gets their own side.
    with get_connection() as conn:
        lines = [says(20), says(25)] if f1 < f2 else [says(25), says(20)]
        conn.execute("UPDATE duplicate_pairs SET conflict_lines = %s::jsonb WHERE org_id = %s AND doc_a = %s",
                     (json.dumps([lines]), org, min(f1, f2)))
    _pair(org, g1, g2, "conflict")    # one owner left: the admin's
    _pair(org, o1, o2, "outdated")    # no owner: the admin's
    client.put("/admin/organise", json={"enabled": True}, cookies=admin)

    with get_connection(org_id=org) as conn:
        assert owners.refresh(conn, org, None) == 7
    with get_connection() as conn:
        asked = {r[0] for r in conn.execute("SELECT document_id::text FROM organise_asks WHERE org_id = %s",
                                            (org,)).fetchall()}
    assert asked == {mine_stale, c1, c2, e1, e2, f1, f2}

    # The admin sees everything, marked; the bell counts only the admin's items.
    page = client.get("/admin/organise", cookies=admin).json()
    waiting = {",".join(sorted(d["id"] for d in g["documents"])): g["waiting"] for g in page["groups"]}
    assert waiting[",".join(sorted((c1, c2)))]["owner"] == rahul_email
    assert waiting[",".join(sorted((d1, d2)))] is None
    stale_waiting = {d["id"]: d["waiting"] for d in page["stale"]}
    assert stale_waiting[mine_stale]["escalated"] is False and stale_waiting[left_stale] is None
    conflicts = {",".join(sorted(d["id"] for d in c["documents"])): c["waiting"] for c in page["conflicts"]}
    assert conflicts[",".join(sorted((e1, e2)))]["owner"] == rahul_email
    both = conflicts[",".join(sorted((f1, f2)))]
    assert both["both"] is True and both["owner"] == " and ".join(sorted((rahul_email, priya_email)))
    assert conflicts[",".join(sorted((g1, g2)))] is None
    assert review.open_group_count(org, None) == 4  # d group, g conflict, old version, left_stale

    # The owner: their own items only, and a bell line.
    mine = client.get("/organise/mine", cookies=rahul).json()
    assert [{d["id"] for d in g["documents"]} for g in mine["groups"]] == [{c1, c2}]
    assert [d["id"] for d in mine["stale"]] == [mine_stale] and mine["outdated"] == []
    assert [{d["id"] for d in c["documents"]} for c in mine["conflicts"]] == [{e1, e2}]
    [notice] = mine["notices"]
    assert notice["document"]["id"] == f1 and notice["colleague"] == priya_email
    assert notice["lines"] == [says(20)]
    raw = client.get("/organise/mine", cookies=rahul).text
    assert f2 not in raw and "Secret" not in raw and says(25) not in raw  # her file is never sent
    bell = client.get("/notifications", cookies=rahul).json()["items"]
    assert any(i["title"] == "6 of your files to tidy up" and i["href"] == "/cleanup" for i in bell)
    hers = client.get("/organise/mine", cookies=priya).json()
    assert hers["groups"] == [] and hers["conflicts"] == []
    assert [(n["document"]["id"], n["colleague"]) for n in hers["notices"]] == [(f2, rahul_email)]
    assert hers["notices"][0]["lines"] == [says(25)]
    assert f1 not in str(hers) and says(20) not in str(hers)
    assert client.post("/organise/mine/dismiss", json={"documents": [f1, f2]},
                       cookies=priya).status_code == 404  # neither decides it alone
    assert client.post("/organise/mine/remove", json={"document": f2}, cookies=rahul).status_code == 404
    assert client.post("/organise/mine/keep", json={"documents": [c1, c2], "keep": c1},
                       cookies=priya).status_code == 404
    assert client.post("/organise/mine/keep", json={"documents": [d1, d2], "keep": d1},
                       cookies=rahul).status_code == 404  # not his alone

    # He decides: Keep, then moving the replaced copy to Trash asks for his sign-in.
    assert client.post("/organise/mine/keep", json={"documents": [c1, c2], "keep": c1},
                       cookies=rahul).json() == {"decided": 1}
    r = client.post("/organise/mine/remove", json={"document": c2}, cookies=rahul)
    assert (r.status_code, r.json()["detail"]) == (409, "google_not_connected")
    assert client.post("/organise/mine/remove", json={"document": c1}, cookies=rahul).status_code == 404

    # The weekly digest: one email per owner, once.
    assert owners.send_digests(org) == 2  # Rahul and Priya
    assert owners.send_digests(org) == 0

    # 14 days undecided: the admin is told too.
    with get_connection() as conn:
        conn.execute("UPDATE organise_asks SET asked_at = now() - interval '15 days' WHERE document_id = %s",
                     (mine_stale,))
    assert review.open_group_count(org, None) == 5
    page = client.get("/admin/organise", cookies=admin).json()
    assert {d["id"]: d["waiting"] for d in page["stale"]}[mine_stale]["escalated"] is True

    # Removed from Handbook only: gone now, skipped by sync, back after undo.
    r = client.post("/admin/organise/remove-from-handbook", json={"document": left_stale}, cookies=admin)
    assert r.json() == {"removed": True, "title": "Old Offsite Agenda"}
    with get_connection() as conn:
        assert conn.execute("SELECT 1 FROM documents WHERE id = %s", (left_stale,)).fetchone() is None
    from app.ingestion.pipeline import _without_removed
    from app.sources.base import SourceRef

    refs = [SourceRef(external_id=f"f-{left_stale}", title="x"), SourceRef(external_id="other", title="y")]
    assert [r.external_id for r in _without_removed(org, "google", None, refs)] == ["other"]
    assert [x["title"] for x in client.get("/admin/organise", cookies=admin).json()["removed"]] == ["Old Offsite Agenda"]
    assert client.post("/admin/organise/restore", json={"provider": "google", "external_id": f"f-{left_stale}"},
                       cookies=admin).json() == {"restored": True}
    assert len(_without_removed(org, "google", None, refs)) == 2

    # The owner leaves: his files are the admin's.
    with get_connection() as conn:
        conn.execute("DELETE FROM users WHERE id = %s", (str(rahul_user.id),))
    page = client.get("/admin/organise", cookies=admin).json()
    assert {d["id"]: d["waiting"] for d in page["stale"]}[mine_stale] is None
    assert all(c["waiting"] is None for c in page["conflicts"])
