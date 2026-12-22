"""Phase 13d: chat router (SSE streaming).

The agent itself is faked (RecordingLLM + KeywordEmbedder + TopicAwareVectorStore,
same fakes as test_streaming.py/test_recovery.py) via a FastAPI dependency
override, so these tests never load a real embedding/reranker model or call a
real LLM. Conversation memory is the REAL Postgres-backed store (requires_db)
because the conversation-ownership check queries the real `conversations`
table directly — that's the property under test.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.agent.policy_agent import PolicyAgent
from app.agent.workspace_agent import WorkspaceAgent
from app.config.settings import RagSettings, RecoverySettings, ReuseSettings
from app.memory import build_conversation_store
from app.rag.pipeline import RagPipeline
from app.rag.prompts import WORKSPACE_PROMPT_PROFILE

from .conftest import requires_db
from .fakes import KeywordEmbedder, RecordingLLM, TopicAwareVectorStore

FALLBACK = "I don't have information on that in the available policy documents."
WORKSPACE_FALLBACK = "I don't have anything about that in this workspace's connected content."


@pytest.fixture(autouse=True)
def _auth_env(monkeypatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-jwt-secret-do-not-use-in-prod")
    # Word-paced SSE sleeps in production; keep API tests instant.


def _fake_agent(org_id: str, *, memory=None) -> PolicyAgent:
    llm = RecordingLLM(answer="You get 25 days of annual leave. [1]")
    store = TopicAwareVectorStore(
        org_id, [("doc-1", "Employees get 25 days of paid annual leave per year.")]
    )
    pipeline = RagPipeline(
        llm=llm,
        embedder=KeywordEmbedder(),
        store=store,
        settings=RagSettings(top_k=3, similarity_threshold=0.35, fallback_response=FALLBACK),
        memory=memory,
        web_search=None,
        retriever=None,
        reuse_settings=ReuseSettings(enabled=False),
        recovery_settings=RecoverySettings(enabled=False),
    )
    return PolicyAgent(pipeline)


def _fake_workspace_agent(org_id: str, *, memory=None) -> WorkspaceAgent:
    """Mirrors ``_fake_agent`` but with the workspace prompt profile + fallback,
    and store content that answers a workspace-flavored question — so a test
    can tell (via ``source``/answer text) which agent actually ran."""
    llm = RecordingLLM(answer="The launch was delayed to October 15th.")
    store = TopicAwareVectorStore(
        org_id, [("doc-1", "The Q3 launch was delayed to October 15th.")]
    )
    pipeline = RagPipeline(
        llm=llm,
        embedder=KeywordEmbedder(),
        store=store,
        settings=RagSettings(
            top_k=3, similarity_threshold=0.35, fallback_response=WORKSPACE_FALLBACK
        ),
        memory=memory,
        web_search=None,
        retriever=None,
        reuse_settings=ReuseSettings(enabled=False),
        recovery_settings=RecoverySettings(enabled=False),
        prompt_profile=WORKSPACE_PROMPT_PROFILE,
    )
    return WorkspaceAgent(pipeline)


@pytest.fixture
def client_and_session(store, org_cleanup, monkeypatch):
    from app.api.main import create_app
    from app.auth import create_admin, create_session_token

    org_id = store.create_organization(f"Chat API Test Org {uuid.uuid4().hex[:8]}")
    org_cleanup.append(org_id)
    user = create_admin(f"chatapi-{uuid.uuid4().hex[:8]}@example.com", org_id)
    token = create_session_token(user)

    app = create_app()
    memory = build_conversation_store()
    policy = _fake_agent(org_id, memory=memory)
    workspace = _fake_workspace_agent(org_id, memory=memory)
    # Chat loads agents lazily via get_* (no FastAPI Depends) — monkeypatch so
    # tests never construct the real embedding/reranker singletons.
    monkeypatch.setattr("app.api.chat_stream.get_policy_agent", lambda: policy)
    monkeypatch.setattr("app.api.chat_stream.get_workspace_agent", lambda: workspace)
    monkeypatch.setattr("app.agent.routing._try_question_route", lambda *a, **k: None)

    client = TestClient(app)
    return client, {"session": token}, org_id, memory


def _parse_sse(raw_text: str) -> list[tuple[str, str]]:
    events = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        lines = block.strip().split("\n")
        event = lines[0].removeprefix("event: ")
        data = lines[1].removeprefix("data: ")
        events.append((event, data))
    return events


@requires_db
def test_chat_stream_requires_a_session():
    from app.api.main import create_app

    client = TestClient(create_app())
    response = client.post("/chat/stream", json={"question": "How many leave days?"})
    assert response.status_code == 401


@requires_db
def test_chat_stream_requires_a_question(client_and_session):
    client, cookies, org_id, _ = client_and_session
    response = client.post("/chat/stream", json={"question": "  "}, cookies=cookies)
    assert response.status_code == 400


@requires_db
def test_chat_stream_returns_tokens_then_done_event(client_and_session):
    client, cookies, org_id, _ = client_and_session
    response = client.post(
        "/chat/stream",
        json={"question": "How many annual leave days do I get?"},
        cookies=cookies,
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    events = _parse_sse(response.text)
    token_events = [e for e in events if e[0] == "token"]
    done_events = [e for e in events if e[0] == "done"]

    assert len(token_events) > 0
    assert len(done_events) == 1

    reassembled = "".join(json.loads(data) for _, data in token_events)
    done_payload = json.loads(done_events[0][1])
    assert reassembled == done_payload["answer"] == "You get 25 days of annual leave. [1]"
    assert done_payload["grounded"] is True
    assert done_payload["source"] == "policy"


@requires_db
def test_chat_stream_rejects_conversation_id_from_another_org(
    client_and_session, store, org_cleanup
):
    client, cookies, org_id, memory = client_and_session

    other_org = store.create_organization(f"Chat API Other Org {uuid.uuid4().hex[:8]}")
    org_cleanup.append(other_org)
    other_conversation_id = memory.create_conversation(other_org)

    response = client.post(
        "/chat/stream",
        json={"question": "How many annual leave days?", "conversation_id": other_conversation_id},
        cookies=cookies,
    )
    assert response.status_code == 404


@requires_db
def test_chat_stream_rejects_another_members_conversation(client_and_session):
    """A conversation is personal: same org, same scope, different person => 404.

    The org+workspace pair only says this member may ask here; it never said
    this exchange was theirs. Regression guard for chat history being the one
    personal surface scoped by org alone.
    """
    from app.auth import create_admin, create_session_token

    client, cookies, org_id, _memory = client_and_session

    created = client.post("/chat/conversations", json={}, cookies=cookies)
    assert created.status_code == 200
    conversation_id = created.json()["conversation_id"]

    # The owner can resume it.
    assert (
        client.post(
            "/chat/stream",
            json={"question": "How many annual leave days?", "conversation_id": conversation_id},
            cookies=cookies,
        ).status_code
        == 200
    )

    other = create_admin(f"chatapi-other-{uuid.uuid4().hex[:8]}@example.com", org_id)
    other_cookies = {"session": create_session_token(other)}

    response = client.post(
        "/chat/stream",
        json={"question": "How many annual leave days?", "conversation_id": conversation_id},
        cookies=other_cookies,
    )
    assert response.status_code == 404


@requires_db
def test_chat_stream_emits_error_event_when_llm_is_rate_limited(client_and_session, monkeypatch):
    """FreeLLMAPI 429 must not crash the ASGI stream — surface a chat error."""
    from app.core.exceptions import LLMProviderError

    client, cookies, _org_id, _ = client_and_session

    class _BoomAgent:
        def answer_stream(self, question, org_id, conversation_id=None, workspace_id=None, viewer=None):
            raise LLMProviderError(
                "LLM API error: Error code: 429 - All models exhausted"
            )

    monkeypatch.setattr("app.api.chat_stream.get_policy_agent", lambda: _BoomAgent())

    response = client.post(
        "/chat/stream",
        json={"question": "How many leave days?"},
        cookies=cookies,
    )
    assert response.status_code == 200
    # Progress lines ("Choosing where to look") may come first.
    events = [e for e in _parse_sse(response.text) if e[0] != "status"]
    assert events, "expected an SSE error event"
    assert events[0][0] == "error"
    payload = json.loads(events[0][1])
    assert "try again" in payload["message"].lower()
    assert "llm_base_url" not in payload["message"].lower()
    assert "free routes" not in payload["message"].lower()


def test_user_facing_llm_error_detects_exhausted_routes():
    from app.api.chat_stream import _user_facing_llm_error
    from app.core.exceptions import LLMProviderError

    msg = _user_facing_llm_error(
        LLMProviderError("Error code: 429 - All models exhausted: 60 routes checked")
    )
    assert "try again" in msg.lower()
    assert "llm_base_url" not in msg.lower()
    assert "free routes" not in msg.lower()


@requires_db
def test_create_conversation_scoped_to_session_org(client_and_session):
    client, cookies, org_id, memory = client_and_session
    response = client.post("/chat/conversations", cookies=cookies)
    assert response.status_code == 200
    conversation_id = response.json()["conversation_id"]

    # The created conversation must actually be scoped to this org in the DB.
    from app.db.connection import get_connection

    with get_connection() as conn:
        row = conn.execute(
            "SELECT org_id::text FROM conversations WHERE id = %s", (conversation_id,)
        ).fetchone()
    assert row[0] == org_id

    # And using it on the next chat call must be accepted (not 404).
    chat_response = client.post(
        "/chat/stream",
        json={"question": "How many annual leave days?", "conversation_id": conversation_id},
        cookies=cookies,
    )
    assert chat_response.status_code == 200


# --- Workspace-within-a-Workspace: chat scoped to a sub-workspace (Task 10) ---


@requires_db
def test_chat_stream_rejects_workspace_id_for_non_member(client_and_session, store, org_cleanup):
    from app.auth.users import create_admin
    from app.workspaces import create_workspace

    client, _cookies, org_id, _memory = client_and_session
    owner = create_admin(f"owner-{uuid.uuid4().hex[:8]}@example.com", org_id)
    stranger = create_admin(f"stranger-{uuid.uuid4().hex[:8]}@example.com", org_id)
    workspace_id = create_workspace(org_id, "Meeting Notes", owner.id)

    from app.auth import create_session_token

    stranger_cookies = {"session": create_session_token(stranger)}
    response = client.post(
        "/chat/stream",
        json={"question": "What was decided?", "workspace_id": workspace_id},
        cookies=stranger_cookies,
    )
    assert response.status_code == 403


@requires_db
def test_create_conversation_scoped_to_workspace(client_and_session, store, org_cleanup):
    from app.auth.users import create_admin
    from app.workspaces import create_workspace

    client, cookies, org_id, memory = client_and_session
    owner = create_admin(f"owner-{uuid.uuid4().hex[:8]}@example.com", org_id)
    workspace_id = create_workspace(org_id, "Meeting Notes", owner.id)

    from app.auth import create_session_token

    owner_cookies = {"session": create_session_token(owner)}
    response = client.post(
        "/chat/conversations", json={"workspace_id": workspace_id}, cookies=owner_cookies
    )
    assert response.status_code == 200
    conversation_id = response.json()["conversation_id"]

    from app.db.connection import get_connection

    with get_connection() as conn:
        row = conn.execute(
            "SELECT workspace_id::text FROM conversations WHERE id = %s", (conversation_id,)
        ).fetchone()
    assert row[0] == workspace_id


@requires_db
def test_workspace_conversation_id_rejected_without_matching_workspace_id(
    client_and_session, store, org_cleanup
):
    """A conversation created under workspace A must not be usable via the
    org-wide chat (no workspace_id) or a sibling workspace -- proves the
    conversation_id scope check is keyed on workspace_id, not just org_id."""
    from app.auth.users import create_admin
    from app.workspaces import create_workspace

    client, cookies, org_id, memory = client_and_session
    owner = create_admin(f"owner-{uuid.uuid4().hex[:8]}@example.com", org_id)
    workspace_a = create_workspace(org_id, "Workspace A", owner.id)
    workspace_b = create_workspace(org_id, "Workspace B", owner.id)

    from app.auth import create_session_token

    owner_cookies = {"session": create_session_token(owner)}
    create_resp = client.post(
        "/chat/conversations", json={"workspace_id": workspace_a}, cookies=owner_cookies
    )
    conversation_id = create_resp.json()["conversation_id"]

    # Org-wide chat (no workspace_id) must not accept workspace A's conversation.
    org_wide_response = client.post(
        "/chat/stream",
        json={"question": "hi", "conversation_id": conversation_id},
        cookies=owner_cookies,
    )
    assert org_wide_response.status_code == 404

    # Sibling workspace B must not accept workspace A's conversation either.
    sibling_response = client.post(
        "/chat/stream",
        json={
            "question": "hi",
            "conversation_id": conversation_id,
            "workspace_id": workspace_b,
        },
        cookies=owner_cookies,
    )
    assert sibling_response.status_code == 404

    # The matching workspace accepts it.
    matching_response = client.post(
        "/chat/stream",
        json={
            "question": "How many annual leave days?",
            "conversation_id": conversation_id,
            "workspace_id": workspace_a,
        },
        cookies=owner_cookies,
    )
    assert matching_response.status_code == 200


# --- Workspace Agent split: routing picks WorkspaceAgent, not PolicyAgent ---


@requires_db
def test_org_wide_chat_uses_policy_agent(client_and_session):
    """No workspace_id -> PolicyAgent (unchanged) answers, source == 'policy'."""
    client, cookies, org_id, _memory = client_and_session
    response = client.post(
        "/chat/stream",
        json={"question": "How many annual leave days do I get?"},
        cookies=cookies,
    )
    assert response.status_code == 200
    events = _parse_sse(response.text)
    done = json.loads([e for e in events if e[0] == "done"][0][1])
    assert done["source"] == "policy"
    assert done["answer"] == "You get 25 days of annual leave. [1]"


@requires_db
def test_an_absurdly_long_question_is_rejected_before_it_reaches_the_embedder(
    client_and_session,
):
    """The embedding model 400s past its context window; reject it up front.

    Same failure class as the chunk character ceiling: production hit
    INPUT_TOKEN_LIMIT_EXCEEDED from the embedding endpoint, which would surface
    here as an opaque 500 mid-stream rather than something the user can act on.
    """
    from app.api.chat_stream import MAX_QUESTION_CHARS

    client, cookies, _org_id, _ = client_and_session
    response = client.post(
        "/chat/stream",
        json={"question": "leave policy " * (MAX_QUESTION_CHARS // 4)},
        cookies=cookies,
    )
    assert response.status_code == 400
    assert "too long" in response.json()["detail"]

    # A normal question of any realistic length is untouched.
    ok = client.post(
        "/chat/stream",
        json={"question": "How many annual leave days do I get?"},
        cookies=cookies,
    )
    assert ok.status_code == 200


@requires_db
def test_workspace_chat_uses_workspace_agent(client_and_session, store, org_cleanup):
    """A workspace_id request is answered by WorkspaceAgent, source == 'workspace'."""
    from app.auth import create_session_token
    from app.auth.users import create_admin
    from app.workspaces import create_workspace

    client, _cookies, org_id, _memory = client_and_session
    owner = create_admin(f"owner-{uuid.uuid4().hex[:8]}@example.com", org_id)
    workspace_id = create_workspace(org_id, "Meeting Notes", owner.id)
    owner_cookies = {"session": create_session_token(owner)}

    response = client.post(
        "/chat/stream",
        json={"question": "What was decided about the launch?", "workspace_id": workspace_id},
        cookies=owner_cookies,
    )
    assert response.status_code == 200
    events = _parse_sse(response.text)
    done = json.loads([e for e in events if e[0] == "done"][0][1])
    assert done["source"] == "workspace"
    assert "October 15th" in done["answer"]


@requires_db
def test_suggestions_from_connected_sources(client_and_session, store):
    """Chips come from this org's docs / GitHub repos — not hardcoded copy."""
    client, cookies, org_id, _ = client_and_session
    from app.db.connection import get_connection
    import json as _json

    with get_connection() as conn:
        conn.execute(
            "INSERT INTO documents (org_id, title, source_uri) VALUES (%s, %s, %s)",
            (org_id, "Parental Leave Handbook", "notion://example"),
        )
        conn.execute(
            """
            INSERT INTO oauth_connections (
              org_id, provider, external_workspace_id, external_workspace_name,
              access_token_encrypted, source_config
            ) VALUES (
              %s, 'github', 'inst-1', '18sana', %s, %s::jsonb
            )
            """,
            (
                org_id,
                "encrypted-test",
                _json.dumps(
                    {
                        "repository_selection": "selected",
                        "repos": [
                            {
                                "full_name": "18sana/LiveDemoRepo",
                                "description": "Demo app",
                                "topics": [],
                            }
                        ],
                    }
                ),
            ),
        )
        conn.commit()

    policy = client.get("/chat/suggestions?agent=policy", cookies=cookies)
    assert policy.status_code == 200
    pq = policy.json()["questions"]
    assert pq and any("Parental Leave Handbook" in q for q in pq)
    assert all("maternity" not in q.lower() for q in pq)

    code = client.get("/chat/suggestions?agent=github", cookies=cookies)
    assert code.status_code == 200
    cq = code.json()["questions"]
    assert cq and any("LiveDemoRepo" in q for q in cq)
    assert all("Fact-Verification" not in q for q in cq)

    # No agent = every connected source, which is what the single Ask box asks
    # for. Both a document title and a repo name must survive, or the empty
    # state hides a source from anyone who never asked about it.
    combined = client.get("/chat/suggestions", cookies=cookies)
    assert combined.status_code == 200
    body = combined.json()
    assert body["agent"] is None, "no single agent produced these"
    joined = " ".join(body["questions"])
    assert "Parental Leave Handbook" in joined
    assert "LiveDemoRepo" in joined
    assert "github" in body["sources"]


@requires_db
def test_a_visual_question_streams_a_chart_not_rag(client_and_session, monkeypatch):
    """The member asks in Ask. Numbers still come from activity_facts; RAG
    must not run, or it would invent a total from chunk text."""
    from app.agent.base import AgentResponse
    from app.agent.routing import RoutingDecision
    from app.insights.resolve import ChartSpec

    client, cookies, org_id, _ = client_and_session
    spec = ChartSpec(
        metric="issues_completed",
        group_by="subject",
        period="month",
        chart="pie",
    )
    panel = {
        "id": "ask:issues_completed:subject",
        "provider": "linear",
        "title": "Tasks completed by team",
        "chart": "pie",
        "group_by": "subject",
        "unit": "tasks",
        "caveat": "",
        "points": [
            {
                "bucket": "2026-01-01T00:00:00+00:00",
                "group": "Engineering",
                "series": None,
                "value": 2,
            }
        ],
        "measured_since": None,
    }
    monkeypatch.setattr(
        "app.api.chat_stream.choose_agent",
        lambda *a, **k: RoutingDecision("insights", "chart", chart_spec=spec),
    )

    class _FakeInsights:
        def answer_stream(self, *args, **kwargs):
            response = AgentResponse(
                answer="Tasks completed by team",
                grounded=True,
                source="linear",
                chart=panel,
                chart_period="month",
            )
            return iter([response.answer]), response

        def answer(self, *args, **kwargs):
            chunks, response = self.answer_stream(*args, **kwargs)
            list(chunks)
            return response

    monkeypatch.setattr("app.api.chat_stream.get_insights_agent", lambda: _FakeInsights())

    response = client.post(
        "/chat/stream",
        json={
            "question": (
                "create a visual representation of task completion "
                "in team aggregated by team"
            ),
            "mode": "chart",
        },
        cookies=cookies,
    )
    assert response.status_code == 200
    events = _parse_sse(response.text)
    done = json.loads([data for event, data in events if event == "done"][0])
    assert done["routing_reason"] == "chart"
    assert done["agent"] == "insights"
    assert done["source"] == "linear"
    assert done["chart"]["title"] == "Tasks completed by team"
    assert done["chart"]["chart"] == "pie"
    assert done["chart"]["points"][0]["group"] == "Engineering"


@requires_db
def test_a_chart_intent_that_cannot_chart_does_not_fall_through_to_rag(
    client_and_session, monkeypatch
):
    """A refusal must list what is countable. RAG would invent a number."""
    from app.agent.insights_agent import InsightsAgent
    from app.agent.routing import RoutingDecision

    client, cookies, org_id, _ = client_and_session
    monkeypatch.setattr(
        "app.api.chat_stream.choose_agent",
        lambda *a, **k: RoutingDecision(
            "insights",
            "chart-refuse",
            chart_refusal=(
                "I can't chart that from your connected apps. "
                "What I can show: tasks completed."
            ),
        ),
    )
    monkeypatch.setattr("app.api.chat_stream.get_insights_agent", InsightsAgent)

    response = client.post(
        "/chat/stream",
        json={"question": "show me a chart of team happiness", "mode": "chart"},
        cookies=cookies,
    )
    assert response.status_code == 200
    events = _parse_sse(response.text)
    done = json.loads([data for event, data in events if event == "done"][0])
    assert done["grounded"] is False
    assert done["chart"] is None
    assert "tasks completed" in done["answer"].lower()


def test_a_chart_asked_in_normal_ask_points_to_chart_mode(client_and_session, monkeypatch):
    """The question check (not a word list) read a chart ask; the hint is
    the answer and the Turn on Chart button rides on it."""
    from app.agent.routing import RoutingDecision
    from app.insights.resolve import CHART_MODE_HINT

    client, cookies, _, _ = client_and_session
    monkeypatch.setattr(
        "app.api.chat_stream.choose_agent",
        lambda *a, **k: RoutingDecision("insights", "chart-mode-off", chart_refusal=CHART_MODE_HINT),
    )
    response = client.post("/chat/stream", json={"question": "show me PRs as a graph"},
                           cookies=cookies)
    done = json.loads([d for e, d in _parse_sse(response.text) if e == "done"][0])
    assert done["chart_hint"] is True
    assert done["answer"].startswith("**Charts are in Chart mode**")


def _reshape_setup(monkeypatch, rewritten):
    from app.agent.routing import RoutingDecision
    from app.memory.conversations import ConversationTurnRow

    calls = []

    def choose(*a, **k):
        calls.append(k.get("allow_reshape"))
        if k.get("allow_reshape"):
            return RoutingDecision("policy", "reshape")
        return RoutingDecision("policy", "probe")

    last = ConversationTurnRow(0, "What is the leave policy?", "25 days [1].", None,
                               [{"n": 1, "document_id": "d"}], None, {"source": "notion"})
    monkeypatch.setattr("app.api.chat_stream.choose_agent", choose)
    monkeypatch.setattr("app.api.chat_stream._last_turn", lambda *a, **k: last)
    monkeypatch.setattr("app.api.chat_stream.reshape_answers.reshapeable", lambda *a, **k: True)
    monkeypatch.setattr("app.api.chat_stream.reshape_answers.reshape", lambda *a, **k: rewritten)
    return calls


def test_a_reshape_answers_from_the_last_turn_without_searching(client_and_session, monkeypatch):
    client, cookies, _, _ = client_and_session
    calls = _reshape_setup(monkeypatch, ("Short: 25 days [1].", [{"n": 1, "document_id": "d"}]))
    monkeypatch.setattr("app.api.chat_stream._invoke_with_plan",
                        lambda *a, **k: pytest.fail("a reshape must not search"))
    response = client.post("/chat/stream", json={"question": "make it shorter"}, cookies=cookies)
    done = json.loads([d for e, d in _parse_sse(response.text) if e == "done"][0])
    assert done["routing_reason"] == "reshape"
    assert done["answer"] == "Short: 25 days [1]."
    assert done["cited"] == [{"n": 1, "document_id": "d"}]
    assert done["source"] == "notion"
    assert calls == [True]


def test_a_failed_reshape_is_answered_as_usual(client_and_session, monkeypatch):
    client, cookies, _, _ = client_and_session
    calls = _reshape_setup(monkeypatch, None)
    response = client.post("/chat/stream", json={"question": "make it shorter"}, cookies=cookies)
    done = json.loads([d for e, d in _parse_sse(response.text) if e == "done"][0])
    assert done["routing_reason"] == "probe"
    assert calls == [True, False]  # routed again, without the reshape option


def test_chart_mode_reaches_routing(client_and_session, monkeypatch):
    from app.agent.routing import RoutingDecision

    client, cookies, _, _ = client_and_session
    seen = {}

    def choose(*a, **k):
        seen.update(k)
        return RoutingDecision("insights", "chart-refuse", chart_refusal="no")

    monkeypatch.setattr("app.api.chat_stream.choose_agent", choose)
    client.post("/chat/stream", json={"question": "PRs by label", "mode": "chart"},
                cookies=cookies)
    assert seen["chart_mode"] is True


def test_the_done_event_labels_the_saved_turn(monkeypatch):
    """A reopened chat draws the pill from what the turn kept."""
    from app.api import chat_stream

    seen = {}
    monkeypatch.setattr(chat_stream.conversation_store, "set_last_turn_meta",
                        lambda cid, q, meta: seen.update(cid=cid, q=q, meta=meta))
    event = chat_stream._done_event("conv-1", "what is the leave policy?",
                             {"source": "notion", "agent": "notion", "citations": [{}]})
    assert event.startswith("event: done")
    assert seen == {"cid": "conv-1", "q": "what is the leave policy?",
                    "meta": {"source": "notion", "agent": "notion", "citation_count": 1}}


def test_a_failed_label_never_costs_the_answer(monkeypatch):
    from app.api import chat_stream

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(chat_stream.conversation_store, "set_last_turn_meta", boom)
    assert chat_stream._done_event("conv-1", "q", {"source": "none"}).startswith("event: done")


def test_live_is_claimed_only_for_a_read_the_answer_cites():
    """"Notion · live" showed beside an answer whose sources were all Slack."""
    from types import SimpleNamespace

    from app.api.chat_stream import _shown_live

    reads = [{"provider": "notion", "fetched_at": "t1", "document_id": "n1"},
             {"provider": "linear", "fetched_at": "t2", "document_id": "l1"},
             {"provider": "linear", "fetched_at": "t3", "document_id": "l2"}]
    result = SimpleNamespace(live_sources=reads,
                             cited=[{"document_id": "l1"}, {"document_id": "l2"}, {"document_id": "s1"}])
    assert _shown_live(result) == [{"provider": "linear", "fetched_at": "t2"}]
    assert _shown_live(SimpleNamespace(live_sources=reads, cited=[])) == []



def test_chart_starters_come_from_what_the_scope_can_chart():
    """Never page copy: a metric's own label, by a field the data holds, or
    over time, each naming a chart type no earlier starter used."""
    from app.api.chat_starters import chart_starters
    from app.insights import registry

    priority = next(a for a in registry.ATTRS if a.key == "priority_label")
    metrics = [registry.get("issue_states"), registry.get("prs_merged"),
               registry.get("drive_docs_changed")]
    got = chart_starters(metrics, {"issue_states": (priority,)})
    assert got == ["Bar chart of files created or edited by person in Google Drive",
                   "Pie chart of where the work sits by priority in Linear",
                   "Line chart of pull requests merged per week in GitHub over the last 3 months"]


def test_chart_starters_cover_each_source_and_its_document_tables():
    """Document tables are offered by their own columns and page title, a
    metric with nothing recorded is not offered, and every source gets a turn
    before any repeats."""
    from app.api.chat_starters import chart_starters
    from app.doctables.store import TableRef
    from app.insights import registry

    def table(title, provider, cols, rows=4):
        return TableRef(id=title, name="t", columns=cols, row_count=rows, truncated=False,
                        notes=(), document_title=title, provider=provider, source_uri=None)

    tables = [
        table("Support update", "notion", ({"key": "c0", "name": "Month", "type": "category"},
                                           {"key": "c1", "name": "Resolved tickets (tickets)",
                                            "type": "number"})),
        table("Sales log", "google", ({"key": "c0", "name": "Day", "type": "date"},
                                      {"key": "c1", "name": "Revenue", "type": "number"})),
        table("One row", "google", ({"key": "c0", "name": "A", "type": "category"},
                                    {"key": "c1", "name": "B", "type": "number"}), rows=1),
    ]
    metrics = [registry.get("commits_by_author"), registry.get("prs_merged"),
               registry.get("slack_threads"), registry.get("issue_states")]
    recorded = {("github", "commit"), ("slack", "doc_changed"), ("linear", "issue_state")}
    got = chart_starters(metrics, None, tables, recorded)
    assert got == [
        "Bar chart of resolved tickets by month from \u201cSupport update\u201d",
        "Line chart of revenue over time from \u201cSales log\u201d",
        "Pie chart of conversations by channel in Slack",
        "Stacked bar chart of where the work sits by team in Linear, split by state",
        "Area chart of commits per month in GitHub",
    ]
    assert all(" donut" not in q.lower() for q in got)


def test_chart_starters_show_three_when_a_scope_has_two_things():
    """A space with one table and one metric still shows three starters: a
    source is asked for again in a chart type no earlier starter used."""
    from app.api.chat_starters import chart_starters
    from app.doctables.store import TableRef
    from app.insights import registry

    hiring = TableRef(id="h", name="t", row_count=4, truncated=False, notes=(),
                      columns=({"key": "c0", "name": "Role", "type": "category"},
                               {"key": "c1", "name": "Salary", "type": "number"}),
                      document_title="Hiring plan 2026", provider="google", source_uri=None)
    got = chart_starters([registry.get("drive_docs_changed")], None, [hiring], None)
    assert len(got) == 3 and len(set(got)) == 3
    assert len({q.split(" of ")[0] for q in got}) == 3


@requires_db
def test_a_question_builds_its_viewer_once(client_and_session, monkeypatch):
    """Each build reads the user, their aliases and their Google groups."""
    from app.api import chat_stream

    client, cookies, _, _ = client_and_session
    built = []
    real = chat_stream.viewer_for
    monkeypatch.setattr(chat_stream, "viewer_for", lambda s: built.append(1) or real(s))
    client.post("/chat/stream", json={"question": "How many annual leave days do I get?"},
                cookies=cookies)
    assert len(built) == 1
