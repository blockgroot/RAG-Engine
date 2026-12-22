"""chunk_contexts against the real database: a re-saved document gets a new id, so
ingest reads the stored prefixes before the upsert and carries them over."""

from __future__ import annotations

import uuid

import pytest

from app.db.connection import get_connection
from app.vectorstore.pgvector_store import PgVectorStore

_VEC = [0.01] * 1024


@pytest.fixture
def org(org_cleanup):
    with get_connection() as conn:
        row = conn.execute(
            "INSERT INTO organizations (name) VALUES (%s) RETURNING id",
            (f"ctx-{uuid.uuid4().hex[:8]}",),
        ).fetchone()
        conn.commit()
    org_cleanup.append(str(row[0]))
    return str(row[0])


def _save(store, org_id, chunks):
    return store.upsert_source_document(
        org_id, provider="notion", external_id="page-1", title="Leave policy",
        chunks=chunks, embeddings=[_VEC] * len(chunks),
    )


def _rows(org_id):
    with get_connection(org_id=org_id) as conn:
        return conn.execute(
            "SELECT document_id::text, chunk_hash FROM chunk_contexts WHERE org_id = %s::uuid",
            (org_id,),
        ).fetchall()


def test_contexts_survive_the_document_being_replaced(org):
    store = PgVectorStore()
    first = _save(store, org, ["a", "b"])
    store.save_chunk_contexts(org, first, {"ha": "ctx a", "hb": "ctx b"})

    # What ingest does on the next sync: read by the document's source key, then upsert.
    known = store.chunk_contexts(org, provider="notion", external_id="page-1")
    assert known == {"ha": "ctx a", "hb": "ctx b"}

    second = _save(store, org, ["a", "c"])
    assert second != first
    assert _rows(org) == []  # the old row's contexts went with it (FK cascade)

    store.save_chunk_contexts(org, second, {"ha": known["ha"], "hc": "ctx c"})
    assert store.chunk_contexts(org, provider="notion", external_id="page-1") == {
        "ha": "ctx a", "hc": "ctx c"}
    assert {h for _, h in _rows(org)} == {"ha", "hc"}


def test_another_org_and_another_source_see_nothing(org, org_cleanup):
    store = PgVectorStore()
    doc = _save(store, org, ["a"])
    store.save_chunk_contexts(org, doc, {"ha": "ctx a"})

    with get_connection() as conn:
        other = str(conn.execute(
            "INSERT INTO organizations (name) VALUES (%s) RETURNING id",
            (f"ctx-other-{uuid.uuid4().hex[:8]}",),
        ).fetchone()[0])
        conn.commit()
    org_cleanup.append(other)

    assert store.chunk_contexts(other, provider="notion", external_id="page-1") == {}
    assert store.chunk_contexts(org, provider="gdrive", external_id="page-1") == {}
    ws = str(uuid.uuid4())
    assert store.chunk_contexts(org, provider="notion", external_id="page-1", workspace_id=ws) == {}


def test_a_document_left_without_context_is_listed_until_it_has_it(org):
    store = PgVectorStore()
    doc = _save(store, org, ["a", "b", "c"])
    pending = dict(provider="notion", workspace_id=None, limit=10)
    assert store.context_pending_ids(org, **pending) == []

    store.save_chunk_contexts(org, doc, {"ha": "ctx a"}, pending=True)
    assert store.context_pending_ids(org, **pending) == ["page-1"]
    assert store.context_pending_ids(org, provider="gdrive", limit=10) == []

    store.save_chunk_contexts(org, doc, {"ha": "a", "hb": "b", "hc": "c"}, pending=False)
    assert store.context_pending_ids(org, **pending) == []


def test_stored_injection_scores_are_read_by_content_model_and_scope(org, org_cleanup):
    """A re-sync reuses a chunk's score only from this document, this model."""
    store = PgVectorStore()
    doc = _save(store, org, ["a", "b", "c"])
    store.set_injection_scores(doc, {0: 0.02, 1: 0.97, 2: None}, "guard-v1")

    read = store.stored_injection_scores(org, provider="notion", external_id="page-1",
                                         model="guard-v1")
    assert read == {"a": pytest.approx(0.02), "b": pytest.approx(0.97)}  # unscored: absent
    assert store.stored_injection_scores(org, provider="notion", external_id="page-1",
                                         model="guard-v2") == {}
    assert store.stored_injection_scores(org, provider="gdrive", external_id="page-1",
                                         model="guard-v1") == {}

    with get_connection() as conn:
        other = str(conn.execute(
            "INSERT INTO organizations (name) VALUES (%s) RETURNING id",
            (f"ctx-other-{uuid.uuid4().hex[:8]}",),
        ).fetchone()[0])
        conn.commit()
    org_cleanup.append(other)
    assert store.stored_injection_scores(other, provider="notion", external_id="page-1",
                                         model="guard-v1") == {}
