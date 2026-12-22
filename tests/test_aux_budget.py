"""A company's daily background-model calls: past the cap, work waits for a
later sync and a question skips its extra steps, never fails."""

from __future__ import annotations

import pytest

from app.core.exceptions import RateLimiterError
from app.ingestion import pipeline as ingest
from app.ingestion.contextualize import context_prefixes
from app.llm import aux_budget
from app.ratelimit.memory import MemoryRateLimiter

from .test_rewrite_guards import WRONG, _Rewrites


@pytest.fixture
def cap(monkeypatch):
    limiter = MemoryRateLimiter()
    monkeypatch.setattr(aux_budget, "build_rate_limiter", lambda: limiter)
    monkeypatch.setattr("app.ingestion.contextualize.wait_for_background_slot", lambda *a, **k: True)

    def set_cap(n: int) -> None:
        monkeypatch.setenv("AUX_DAILY_CALLS", str(n))

    set_cap(3)
    return set_cap


def test_the_cap_counts_calls_per_company(cap):
    assert [aux_budget.take("a") for _ in range(4)] == [True, True, True, False]
    assert aux_budget.spent("a") and not aux_budget.spent("b")
    assert aux_budget.take("b")


def test_a_page_takes_all_its_calls_or_none(cap):
    assert aux_budget.take("a", 2)
    assert not aux_budget.take("a", 2)  # only 1 left: nothing taken
    assert aux_budget.take("a", 1)


def test_zero_means_no_cap_and_a_limiter_fault_lets_calls_through(cap, monkeypatch):
    cap(0)
    assert all(aux_budget.take("a") for _ in range(10))
    cap(3)

    class _Broken(MemoryRateLimiter):
        def take(self, *a, **k):
            raise RateLimiterError("down")

    monkeypatch.setattr(aux_budget, "build_rate_limiter", lambda: _Broken())
    assert aux_budget.take("a")


class _Contexts:
    def __init__(self):
        self.calls = 0

    def generate(self, prompt, **_k):
        self.calls += 1
        return "A context."


def test_contextualizing_stops_at_the_cap_and_leaves_chunks_bare(cap):
    cap(2)
    llm = _Contexts()
    out = context_prefixes(llm, "doc", ["a", "b", "c"], org_id="a", batch_size=1)
    assert llm.calls == 2 and out[2] is None


def test_a_spent_day_leaves_the_rewrite_as_typed(cap):
    from app.config.settings import MemorySettings, RagSettings, RecoverySettings, ReuseSettings
    from app.memory.base import ConversationContext, Turn
    from app.rag.pipeline import RagPipeline

    from .fakes import InMemoryConversationStore, KeywordEmbedder, RecordingVectorStore

    cap(1)
    aux_budget.take("o")
    llm = _Rewrites(["How much is the health allowance?"])
    pipe = RagPipeline(
        llm=llm, embedder=KeywordEmbedder(), store=RecordingVectorStore("o"),
        settings=RagSettings(top_k=5, similarity_threshold=0.35, fallback_response="idk"),
        memory=InMemoryConversationStore(), web_search=None,
        memory_settings=MemorySettings(recent_turns=3), retriever=None,
        reuse_settings=ReuseSettings(enabled=False), recovery_settings=RecoverySettings(enabled=False),
    )
    context = ConversationContext(summary=None, recent_turns=[
        Turn(turn_index=0, question=WRONG[0][0], answer=WRONG[0][1])])
    got = pipe._rewrite_question("how much was it again?", context, org_id="o")
    assert got == "how much was it again?" and llm.rewrite_prompts == []


class _Store:
    def __init__(self, pending=()):
        self.saved, self.pending, self.replaced = [], list(pending), []

    def chunk_contexts(self, *a, **k):
        return {}

    def save_chunk_contexts(self, org_id, document_id, prefixes, *, pending=False):
        self.saved.append((document_id, pending))

    def context_pending_ids(self, *a, **k):
        return self.pending


def test_enrich_takes_up_pending_documents_and_stops_when_the_day_is_spent(cap, monkeypatch):
    """A sync with nothing new still takes up the backlog; with the day spent it
    fetches nothing and re-embeds nothing, so the backlog waits."""
    from app.config.settings import ContextualSettings

    fetched = []

    class _Adapter:
        def fetch_document(self, external_id):
            fetched.append(external_id)
            raise RuntimeError("stop here")  # fetching is all this test needs

    cfg = ContextualSettings(enabled=True, defer=True, concurrency=1, min_chunks=1)
    store = _Store(pending=["old-1", "old-2"])
    ingest.enrich_source_contextual(
        _Adapter(), "a", provider="notion", external_ids=[], store=store,
        embedder=object(), llm=_Contexts(), guard=object(), contextual=cfg)
    assert fetched == ["old-1", "old-2"]

    fetched.clear()
    cap(1)
    aux_budget.take("a")
    ingest.enrich_source_contextual(
        _Adapter(), "a", provider="notion", external_ids=["new"], store=store,
        embedder=object(), llm=_Contexts(), guard=object(), contextual=cfg)
    assert fetched == []
