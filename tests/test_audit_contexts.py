"""The audit sees what the answer rests on, and only a bounded rest."""

from __future__ import annotations

from types import SimpleNamespace

from app.rag.cite import marked_blocks
from app.rag.pipeline import AUDIT_EXTRA_CHARS, audit_contexts


def _hit(doc):
    return SimpleNamespace(document_id=doc)


def test_marked_blocks_are_zero_based_and_read_lists():
    assert marked_blocks("Leave is 20 days [2]. Carry over 5 [3, 1].") == {1, 2, 0}
    assert marked_blocks("see [docs](https://x) and [4]: note") == set()


def test_cited_documents_and_uncitable_blocks_are_always_kept():
    big = "x" * (AUDIT_EXTRA_CHARS + 1)
    contexts = ["attachment", big, "cited chunk", "same doc, other chunk", big]
    blocks = [None, _hit("a"), _hit("b"), _hit("b"), _hit("c")]
    got = audit_contexts(contexts, blocks, {2})
    assert got == ["attachment", "cited chunk", "same doc, other chunk"]


def test_uncited_passages_fill_the_budget_in_rank_order():
    half = "y" * (AUDIT_EXTRA_CHARS // 2)
    contexts = [half + "1", half + "2", "small"]
    blocks = [_hit("a"), _hit("b"), _hit("c")]
    got = audit_contexts(contexts, blocks, set())
    assert got == [half + "1", "small"]


def test_unaligned_lists_keep_everything():
    assert audit_contexts(["a", "b"], [None], set()) == ["a", "b"]
