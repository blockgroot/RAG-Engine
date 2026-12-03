"""Shared pytest fixtures for the Phase 2 vector-store tests.

These tests need a real Postgres+pgvector database (isolation can only be *proven*
against the real store, not a mock). They are skipped automatically if
``DATABASE_URL`` is not set. See README / CLAUDE.md for how to start a local DB.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Allow `pytest` from the project root to import the app package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv

load_dotenv()

from app.config.settings import DatabaseSettings, LLMSettings, RecoverySettings, ToneSettings  # noqa: E402
from app.db import apply_schema, close_pool, get_connection  # noqa: E402
from app.embeddings import build_embedding_provider  # noqa: E402
from app.memory import build_conversation_store  # noqa: E402
from app.rag import build_rag_pipeline, shutdown_summary_folds  # noqa: E402
from app.rag.prompts import WORKSPACE_PROMPT_PROFILE  # noqa: E402
from app.rag.retrieval import HybridRetriever  # noqa: E402
from app.reranker import build_reranker  # noqa: E402
from app.vectorstore import build_vector_store  # noqa: E402
from app.websearch import build_web_search_provider  # noqa: E402

# Keep pre-recovery fixtures deterministic; recovery is covered in test_recovery.py.
_TONE_OFF = ToneSettings(enabled=False)
_RECOVERY_OFF = RecoverySettings(enabled=False)


@pytest.fixture(scope="session", autouse=True)
def _no_model_warmup_in_tests():
    """Keep API tests from loading multi-GB models they never use.

    ``create_app``'s lifespan warms the embedder/reranker so the first real
    question doesn't pay the model load. That is right in production and pure
    waste here: most API tests (auth, admin, GitHub) never retrieve anything,
    and the tests that do already share session-scoped provider fixtures.
    """
    os.environ.setdefault("MODEL_WARMUP_ON_STARTUP", "false")
    yield


@pytest.fixture(scope="session", autouse=True)
def _close_pool_at_session_end():
    """Drain deferred summary folds, then release the shared connection pool."""
    yield
    shutdown_summary_folds(wait=True, timeout=30.0)
    close_pool()


def _database_available() -> bool:
    return bool(DatabaseSettings.from_env().url)


requires_db = pytest.mark.skipif(
    not _database_available(),
    reason="DATABASE_URL not set — start a Postgres+pgvector DB (see README).",
)


def _llm_available() -> bool:
    return bool(LLMSettings.from_env().model)


requires_llm = pytest.mark.skipif(
    not _llm_available(),
    reason="LLM not configured — set LLM_MODEL/LLM_API_KEY/LLM_BASE_URL (see README).",
)


@pytest.fixture(scope="session")
def embedder():
    """Real local embedding provider (BGE-M3). Loaded once for the session."""
    return build_embedding_provider()


@pytest.fixture(scope="session")
def store():
    """The vector store, with schema ensured."""
    apply_schema()
    return build_vector_store()


@pytest.fixture(scope="session")
def reranker():
    """Cross-encoder reranker (bge-reranker-v2-m3). Loaded once for the session."""
    return build_reranker()


@pytest.fixture(scope="session")
def retriever(store, reranker):
    """Phase 6 hybrid + reranking retriever, shared across pipeline fixtures so the
    reranker model is only loaded once."""
    return HybridRetriever(store=store, reranker=reranker)


@pytest.fixture(scope="session")
def rag(embedder, store, retriever):
    """Phase 3 pipeline: retrieve-gate-generate with the Phase 6 hybrid+rerank
    retriever underneath (memory + web search + recovery + tone-classify OFF), so grounding tests
    stay deterministic while exercising the improved retrieval path."""
    return build_rag_pipeline(
        embedder=embedder,
        store=store,
        memory=None,
        web_search=None,
        retriever=retriever,
        recovery_settings=_RECOVERY_OFF,
        tone_settings=_TONE_OFF,
    )


@pytest.fixture(scope="session")
def rag_workspace(embedder, store, retriever):
    """Same shape as ``rag``, but built with ``WORKSPACE_PROMPT_PROFILE`` — for
    ``WorkspaceAgent`` tests that need the real embedding/LLM/retrieval stack
    (memory + web search OFF, same as ``rag``)."""
    return build_rag_pipeline(
        embedder=embedder,
        store=store,
        memory=None,
        web_search=None,
        retriever=retriever,
        recovery_settings=_RECOVERY_OFF,
        tone_settings=_TONE_OFF,
        prompt_profile=WORKSPACE_PROMPT_PROFILE,
    )


@pytest.fixture(scope="session")
def memory():
    """Conversation store (Postgres-backed)."""
    return build_conversation_store()


@pytest.fixture(scope="session")
def rag_convo(embedder, store, memory, retriever):
    """Phase 5 pipeline with conversation memory ON, web search OFF."""
    return build_rag_pipeline(
        embedder=embedder,
        store=store,
        memory=memory,
        web_search=None,
        retriever=retriever,
        recovery_settings=_RECOVERY_OFF,
    )


@pytest.fixture(scope="session")
def rag_web(embedder, store, retriever):
    """Phase 5 pipeline with the real web-search tool ON, memory OFF."""
    return build_rag_pipeline(
        embedder=embedder,
        store=store,
        memory=None,
        web_search=build_web_search_provider(),
        retriever=retriever,
        recovery_settings=_RECOVERY_OFF,
    )


@pytest.fixture
def org_cleanup():
    """Track org_ids created during a test and cascade-delete them afterwards."""
    created: list[str] = []
    yield created
    if created:
        with get_connection() as conn:
            conn.execute(
                "DELETE FROM organizations WHERE id = ANY(%s::uuid[])",
                (created,),
            )


@pytest.fixture
def signup_email_cleanup():
    """Track emails used in a signup-request test and delete their rows after.

    org_signup_requests.org_id is ON DELETE SET NULL (not CASCADE), so an
    org_cleanup teardown alone would leave the request row behind.
    """
    created: list[str] = []
    yield created
    if created:
        with get_connection() as conn:
            conn.execute(
                "DELETE FROM org_signup_requests WHERE email = ANY(%s::text[])",
                (created,),
            )


@pytest.fixture(scope="session")
def redis_url():
    """A real, throwaway Redis on a free port; skipped without redis-server."""
    import shutil
    import socket
    import subprocess
    import time

    binary = shutil.which("redis-server")
    if not binary:
        pytest.skip("redis-server not installed")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(
        [binary, "--port", str(port), "--save", "", "--appendonly", "no"],
        stdout=subprocess.DEVNULL,
    )
    url = f"redis://127.0.0.1:{port}/0"
    import redis

    for _ in range(50):
        try:
            redis.Redis.from_url(url).ping()
            break
        except redis.ConnectionError:
            time.sleep(0.05)
    yield url
    proc.terminate()
    proc.wait()


@pytest.fixture(autouse=True)
def _no_leftover_call_cap():
    """A test that runs a question in this thread (Slack's handler) sets the
    per-question model-call cap and never clears it; later tests then shared one
    question's 40 calls. Production sets it per request context or thread."""
    from app.llm.openai_provider import _CALLS

    token = _CALLS.set(None)
    yield
    _CALLS.reset(token)


@pytest.fixture(autouse=True)
def _no_small_talk_model(monkeypatch):
    """A refused test question keeps its refusal: the small-talk check would
    otherwise call a real model (`rag.small_talk`; its own tests use the real one)."""
    monkeypatch.setattr("app.rag.small_talk.conversation_reply", lambda message, tools, **k: None)


@pytest.fixture(autouse=True)
def _fresh_rate_limits(monkeypatch):
    """Each test starts with full rate-limit buckets, in memory.

    The buckets are process-global, and TestClient calls all come from one
    address: without this, a late test inherits every earlier test's login
    links and calls and is refused. No REDIS_URL, so a test never counts in a
    real Redis the developer's .env points at.
    """
    from app.ratelimit import clear_rate_limiter_cache
    from app.security import rate_limit

    monkeypatch.delenv("REDIS_URL", raising=False)
    clear_rate_limiter_cache()
    rate_limit._member_counts.clear()
    yield
    clear_rate_limiter_cache()


@pytest.fixture(autouse=True)
def _reset_llm_pacing():
    """Clear the LLM rate-limit window between tests.

    ``app/llm/pacing.py`` keeps a 60-second window of LLM calls in
    process-global state, and ``log_llm_call`` feeds it — so every test with a
    fake LLM contributes. Without this reset, a test late in the session sees a
    window already full of other tests' calls and gets its background slot
    refused, which looks like a broken retry rather than pollution. (It did:
    three test_ingest_progress cases passed alone and failed in a full run.)

    Autouse and unconditional: the leak is invisible in isolation, which is
    exactly the kind of state that must be reset by default rather than
    remembered per file.
    """
    from app.llm import pacing

    pacing.reset_for_tests()
    yield
    pacing.reset_for_tests()


@pytest.fixture
def quiet_shared_queues():
    """Skip when the database holds work that is not this test's.

    ``claim_next``, ``run_once``, ``claim_due`` and the requeue/reap passes act on
    the WHOLE queue. On the shared staging database they claimed real companies'
    sync jobs and ran them through test fakes (job rows overwritten, needs_reauth
    cleared). Use with ``pytestmark = pytest.mark.usefixtures("quiet_shared_queues")``.
    """
    if not os.getenv("DATABASE_URL"):
        return
    with get_connection(all_orgs=True) as conn:
        jobs = conn.execute(
            "SELECT count(*) FROM ingestion_jobs WHERE status IN ('queued', 'running')"
        ).fetchone()[0]
        runs = conn.execute(
            "SELECT count(*) FROM schedulers WHERE status = 'running' "
            "OR (status = 'active' AND next_run_at <= now())"
        ).fetchone()[0]
    if jobs or runs:
        pytest.skip(f"shared queue busy ({jobs} job(s), {runs} due run(s) not ours); "
                    "these tests would take them")


@pytest.fixture
def protected_metric(monkeypatch):
    """A metric carrying every anonymity guard (floor, owners only, a fixed
    second grouping), registered for one test. No production metric uses the
    guards today; this keeps them tested for the next one that does."""
    from app.insights import registry

    metric = registry.Metric(
        key="test_protected", provider="survey", label="Responses by topic",
        chart="diverging_bar", kind="survey", dims=("subject",),
        series_by="state", unit="responses", min_group_count=5, owners_only=True,
    )
    monkeypatch.setitem(registry.METRICS, metric.key, metric)
    return metric
