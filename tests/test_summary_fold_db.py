"""The Postgres store's context, against the real database: turns waiting for a
fold (fewer than FOLD_EVERY past the window) are still returned verbatim."""

from __future__ import annotations

import uuid

import pytest

from app.db.connection import get_connection
from app.memory.pg_store import PgConversationStore


@pytest.fixture
def org(org_cleanup):
    with get_connection() as conn:
        row = conn.execute(
            "INSERT INTO organizations (name) VALUES (%s) RETURNING id",
            (f"fold-{uuid.uuid4().hex[:8]}",),
        ).fetchone()
        conn.commit()
    org_cleanup.append(str(row[0]))
    return str(row[0])


def test_unfolded_turns_stay_in_context_until_folded(org):
    memory = PgConversationStore()
    cid = memory.create_conversation(org)
    for i in range(5):
        memory.append_turn(cid, f"q{i}?", f"a{i}")

    context = memory.get_context(cid, 3)
    assert context.summary is None
    assert [t.turn_index for t in context.recent_turns] == [0, 1, 2, 3, 4]

    memory.set_summary_folded_through(cid, "summary of 0..2", 2)
    context = memory.get_context(cid, 3)
    assert context.summary == "summary of 0..2"
    assert [t.turn_index for t in context.recent_turns] == [2, 3, 4]

    # Never more than window + FOLD_EVERY - 1 verbatim, even when folds fail.
    for i in range(5, 12):
        memory.append_turn(cid, f"q{i}?", f"a{i}")
    assert len(memory.get_context(cid, 3).recent_turns) == 5
