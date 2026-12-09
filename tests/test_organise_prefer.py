"""Answers read the copy a reviewer kept, and only when it is there to read."""

from __future__ import annotations

from app.db.connection import get_connection
from app.rag.retrieval import _prefer_kept
from app.vectorstore.base import RetrievedChunk

from .conftest import requires_db

TEXT = ["Employees get 21 days of paid leave per year."]


def _hit(org, doc, score=0.8):
    return RetrievedChunk(content="x", score=score, document_id=doc, chunk_index=0, org_id=org)


@requires_db
def test_kept_copy_is_preferred(store, org_cleanup):
    org = store.create_organization("organise-prefer")
    org_cleanup.append(org)
    kept, old, handbook, other = (store.add_document(org, t, TEXT, [[1.0] + [0.0] * 1023])
                                  for t in ("Leave Policy", "Copy of Leave Policy", "Handbook", "Office"))
    with get_connection() as conn:
        for (a, b), verdict, keep in (((kept, old), "duplicate", kept), ((old, handbook), "contained", old)):
            a, b = sorted((a, b))
            conn.execute(
                "INSERT INTO duplicate_pairs (org_id, doc_a, doc_b, verdict, status, kept_doc) "
                "VALUES (%s, %s, %s, %s, 'resolved', %s)",
                (org, a, b, verdict, keep),
            )

    hits = [_hit(org, old, 0.9), _hit(org, kept, 0.88), _hit(org, handbook), _hit(org, other)]
    # The old copy goes; the handbook stays (a "contained" pair never hides the larger document).
    assert [h.document_id for h in _prefer_kept(org, hits)] == [kept, handbook, other]
    # An old version marked outdated gives way to the newer one the same way.
    with get_connection() as conn:
        a, b = sorted((other, handbook))
        conn.execute("INSERT INTO duplicate_pairs (org_id, doc_a, doc_b, verdict, status, kept_doc) "
                     "VALUES (%s, %s, %s, 'outdated', 'resolved', %s)", (org, a, b, handbook))
    assert [h.document_id for h in _prefer_kept(org, [_hit(org, other), _hit(org, handbook)])] == [handbook]
    # Without the kept copy among the results (e.g. the asker cannot open it), nothing is hidden.
    assert _prefer_kept(org, [_hit(org, old), _hit(org, other)]) == [_hit(org, old), _hit(org, other)]


def test_a_failed_read_keeps_every_candidate():
    hits = [_hit("not-a-uuid", "also-not-a-uuid")]
    assert _prefer_kept("not-a-uuid", hits) == hits
