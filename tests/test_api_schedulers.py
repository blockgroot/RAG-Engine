"""Prompt-Driven Activity Scheduler, Phase 5: the HTTP surface.

Two things are actually at stake here and both get direct tests:

1. **Self-service without leaking scope.** An ordinary member (not an admin)
   must be able to do all of this, while never seeing another member's
   schedulers or another org's connections.
2. **The chat flow's tool call is untrusted input.** The model can name a
   provider the org has not connected; the endpoint must validate before
   writing, not after.

The chat tests use the real configured remote LLM (skipped without one); the
CRUD tests need no LLM at all.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth import (
    OAuthTokens,
    create_admin,
    create_session_token,
    save_connection,
)
from app.auth.users import invite_member
from app.schedulers import store as sched_store

from .conftest import requires_db, requires_llm


@pytest.fixture(autouse=True)
def _auth_env(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AUTH_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-jwt-secret-do-not-use-in-prod")
    monkeypatch.setenv("EMAIL_SENDER", "console")
    monkeypatch.setenv("API_CORS_ORIGINS", "https://portal.example.com")


@pytest.fixture
def client():
    from app.api.main import create_app

    return TestClient(create_app())


def _org_with_slack(store, org_cleanup, provider="slack"):
    """An org with a connected service, an admin, and a plain member."""
    org_id = store.create_organization(f"Sched API Org {uuid.uuid4().hex[:8]}")
    org_cleanup.append(org_id)
    create_admin(f"admin-{uuid.uuid4().hex[:8]}@example.com", org_id)
    member = invite_member(f"member-{uuid.uuid4().hex[:8]}@example.com", org_id)
    save_connection(
        org_id,
        provider,
        OAuthTokens(
            access_token="fake-token",
            refresh_token=None,
            expires_at=None,
            external_workspace_id=f"ws-{uuid.uuid4().hex[:6]}",
        ),
    )
    return org_id, member, {"session": create_session_token(member)}


@pytest.fixture
def member_org(store, org_cleanup):
    return _org_with_slack(store, org_cleanup)


def _space_with_connection(org_id, user_id, provider="linear", name="Meeting notes"):
    """A sub-workspace the user belongs to, with its OWN connection."""
    from app.workspaces.store import create_workspace

    workspace_id = create_workspace(org_id, name, user_id)
    save_connection(
        org_id,
        provider,
        OAuthTokens(
            access_token="space-token",
            refresh_token=None,
            expires_at=None,
            external_workspace_id=f"sp-{uuid.uuid4().hex[:6]}",
        ),
        workspace_id=workspace_id,
    )
    return workspace_id


# --------------------------------------------------------------------------
# Auth + scoping
# --------------------------------------------------------------------------


@requires_db
def test_every_route_requires_a_session(client):
    assert client.get("/schedulers").status_code == 401
    assert client.get("/schedulers/connections").status_code == 401
    assert client.post("/schedulers", json={}).status_code == 401


@requires_db
def test_an_ordinary_member_can_use_every_route(client, member_org):
    """Self-service is the point: no route may be admin-gated."""
    _, _, cookies = member_org

    connections = client.get("/schedulers/connections", cookies=cookies)
    assert connections.status_code == 200
    assert [c["provider"] for c in connections.json()["connections"]] == ["slack"]

    created = client.post(
        "/schedulers",
        json={"provider": "slack", "frequency": "weekly", "prompt": "What shipped?"},
        cookies=cookies,
    )
    assert created.status_code == 201, created.text
    scheduler_id = created.json()["id"]

    assert [s["id"] for s in client.get("/schedulers", cookies=cookies).json()[
        "schedulers"
    ]] == [scheduler_id]

    patched = client.patch(
        f"/schedulers/{scheduler_id}",
        json={"prompt": "What is stuck?", "frequency": "monthly"},
        cookies=cookies,
    )
    assert patched.status_code == 200
    assert patched.json()["prompt"] == "What is stuck?"
    assert patched.json()["frequency"] == "monthly"

    assert client.delete(f"/schedulers/{scheduler_id}", cookies=cookies).status_code == 204
    assert client.get("/schedulers", cookies=cookies).json()["schedulers"] == []


@requires_db
def test_a_member_never_sees_another_members_schedulers(client, store, org_cleanup):
    """Same org, different person: a scheduler is personal, not org-wide."""
    org_id, member, cookies = _org_with_slack(store, org_cleanup)
    other = invite_member(f"other-{uuid.uuid4().hex[:8]}@example.com", org_id)
    other_cookies = {"session": create_session_token(other)}

    created = client.post(
        "/schedulers",
        json={"provider": "slack", "frequency": "weekly", "prompt": "mine"},
        cookies=cookies,
    )
    scheduler_id = created.json()["id"]

    assert client.get("/schedulers", cookies=other_cookies).json()["schedulers"] == []
    assert client.patch(
        f"/schedulers/{scheduler_id}", json={"prompt": "hijack"}, cookies=other_cookies
    ).status_code == 404
    assert client.delete(
        f"/schedulers/{scheduler_id}", cookies=other_cookies
    ).status_code == 404


@requires_db
def test_a_member_never_sees_another_orgs_connections(client, store, org_cleanup):
    org_a, _, cookies_a = _org_with_slack(store, org_cleanup)
    _org_with_slack(store, org_cleanup, provider="github")

    listed = client.get("/schedulers/connections", cookies=cookies_a).json()
    assert [c["provider"] for c in listed["connections"]] == ["slack"]


@requires_db
def test_creating_against_an_unconnected_service_is_rejected(client, member_org):
    """The org has Slack, not GitHub — this must not create a doomed scheduler."""
    _, _, cookies = member_org

    response = client.post(
        "/schedulers",
        json={"provider": "github", "frequency": "weekly", "prompt": "commits"},
        cookies=cookies,
    )
    assert response.status_code == 400
    assert "not connected" in response.json()["detail"]


@requires_db
def test_unsupported_provider_and_frequency_are_rejected(client, member_org):
    _, _, cookies = member_org

    # Notion may genuinely be connected in an org, but has no activity fetcher
    # yet — offering it would create a scheduler that fails every cycle.
    assert client.post(
        "/schedulers",
        json={"provider": "notion", "frequency": "weekly", "prompt": "pages"},
        cookies=cookies,
    ).status_code == 400
    assert client.post(
        "/schedulers",
        json={"provider": "slack", "frequency": "hourly", "prompt": "x"},
        cookies=cookies,
    ).status_code == 400


@requires_db
def test_prompt_is_required_and_length_bounded(client, member_org):
    _, _, cookies = member_org

    assert client.post(
        "/schedulers",
        json={"provider": "slack", "frequency": "weekly", "prompt": "   "},
        cookies=cookies,
    ).status_code == 400
    assert client.post(
        "/schedulers",
        json={"provider": "slack", "frequency": "weekly", "prompt": "x" * 5000},
        cookies=cookies,
    ).status_code == 400


@requires_db
def test_multiple_schedulers_on_the_same_service_are_allowed(client, member_org):
    """A stated requirement: same service, different questions."""
    _, _, cookies = member_org

    for prompt in ("what shipped", "what is stuck", "what is in review"):
        assert client.post(
            "/schedulers",
            json={"provider": "slack", "frequency": "weekly", "prompt": prompt},
            cookies=cookies,
        ).status_code == 201

    assert len(client.get("/schedulers", cookies=cookies).json()["schedulers"]) == 3


# --------------------------------------------------------------------------
# Chat-driven setup
# --------------------------------------------------------------------------


@requires_db
def test_setup_chat_rejects_empty_and_overlong_conversations(client, member_org):
    _, _, cookies = member_org

    assert client.post(
        "/schedulers/setup-chat", json={"messages": []}, cookies=cookies
    ).status_code == 400
    assert client.post(
        "/schedulers/setup-chat",
        json={"messages": [{"role": "user", "content": "hi"}] * 50},
        cookies=cookies,
    ).status_code == 400


@requires_db
def test_setup_chat_never_trusts_a_hallucinated_provider(
    client, member_org, monkeypatch
):
    """The model's tool call is untrusted input — validate before writing.

    Faked so the refusal is deterministic; the org has Slack connected, and
    the model insists on Notion.
    """
    from app.llm.base import ChatResult, ToolCall

    class _Hallucinating:
        def generate_with_tools(self, messages, tools=None, tool_choice=None, timeout=None):
            return ChatResult(
                text=None,
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="create_scheduler",
                        arguments='{"provider": "notion", "frequency": "weekly", '
                        '"prompt": "page changes"}',
                    )
                ],
            )

    monkeypatch.setattr("app.llm.build_aux_llm_provider", lambda *a, **k: _Hallucinating())
    _, _, cookies = member_org

    response = client.post(
        "/schedulers/setup-chat",
        json={"messages": [{"role": "user", "content": "weekly notion changes"}]},
        cookies=cookies,
    )

    assert response.status_code == 400
    assert client.get("/schedulers", cookies=cookies).json()["schedulers"] == []


@requires_db
def test_setup_chat_asks_a_follow_up_when_the_model_makes_no_tool_call(
    client, member_org, monkeypatch
):
    from app.llm.base import ChatResult

    class _Asking:
        def generate_with_tools(self, messages, tools=None, tool_choice=None, timeout=None):
            return ChatResult(text="How often should this run?", tool_calls=[])

    monkeypatch.setattr("app.llm.build_aux_llm_provider", lambda *a, **k: _Asking())
    _, _, cookies = member_org

    body = client.post(
        "/schedulers/setup-chat",
        json={"messages": [{"role": "user", "content": "slack report please"}]},
        cookies=cookies,
    ).json()

    assert body["done"] is False
    assert body["reply"] == "How often should this run?"
    assert client.get("/schedulers", cookies=cookies).json()["schedulers"] == []


@requires_db
def test_setup_chat_survives_a_malformed_tool_call(client, member_org, monkeypatch):
    """A model failure should re-ask, not surface a JSON parse error."""
    from app.llm.base import ChatResult, ToolCall

    class _Broken:
        def generate_with_tools(self, messages, tools=None, tool_choice=None, timeout=None):
            return ChatResult(
                text=None,
                tool_calls=[
                    ToolCall(id="1", name="create_scheduler", arguments="{not json")
                ],
            )

    monkeypatch.setattr("app.llm.build_aux_llm_provider", lambda *a, **k: _Broken())
    _, _, cookies = member_org

    body = client.post(
        "/schedulers/setup-chat",
        json={"messages": [{"role": "user", "content": "weekly slack summary"}]},
        cookies=cookies,
    ).json()

    assert body["done"] is False
    assert body["reply"]


@requires_db
def test_setup_chat_degrades_when_the_llm_is_unreachable(
    client, member_org, monkeypatch
):
    from app.core.exceptions import ProviderError

    class _Down:
        def generate_with_tools(self, *a, **k):
            raise ProviderError("endpoint down")

    monkeypatch.setattr("app.llm.build_aux_llm_provider", lambda *a, **k: _Down())
    _, _, cookies = member_org

    response = client.post(
        "/schedulers/setup-chat",
        json={"messages": [{"role": "user", "content": "weekly slack summary"}]},
        cookies=cookies,
    )
    assert response.status_code == 503


@requires_db
@requires_llm
@pytest.mark.live_llm
def test_setup_chat_creates_a_scheduler_from_one_complete_message(client, member_org):
    """REAL remote LLM: a fully-specified request should complete in one turn."""
    org_id, member, cookies = member_org

    response = client.post(
        "/schedulers/setup-chat",
        json={
            "messages": [
                {
                    "role": "user",
                    "content": (
                        "Send me a weekly Slack report summarising what the team "
                        "discussed and flag anything urgent."
                    ),
                }
            ]
        },
        cookies=cookies,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["done"] is True, f"expected a tool call, got: {body}"
    assert body["scheduler"]["provider"] == "slack"
    assert body["scheduler"]["frequency"] == "weekly"
    assert body["scheduler"]["prompt"]

    stored = sched_store.list_schedulers(org_id, member.id)
    assert len(stored) == 1
    assert stored[0].id == body["scheduler"]["id"]


@requires_db
@requires_llm
@pytest.mark.live_llm
def test_setup_chat_asks_before_creating_from_a_vague_request(client, member_org):
    """REAL remote LLM: incomplete request must not silently invent the slots."""
    org_id, member, cookies = member_org

    body = client.post(
        "/schedulers/setup-chat",
        json={"messages": [{"role": "user", "content": "I want a report"}]},
        cookies=cookies,
    ).json()

    assert body["done"] is False, f"should have asked, but created: {body}"
    assert body["reply"].strip()
    assert sched_store.list_schedulers(org_id, member.id) == []


# --------------------------------------------------------------------------
# Space scope (Workspace-within-a-Workspace)
# --------------------------------------------------------------------------


@requires_db
def test_connections_lists_the_company_and_each_of_my_spaces(client, member_org):
    """The picker needs both scopes, each carrying its own connections."""
    org_id, member, cookies = member_org
    _space_with_connection(org_id, member.id)

    body = client.get("/schedulers/connections", cookies=cookies).json()

    by_name = {s["name"]: s for s in body["spaces"]}
    assert by_name["Organisation"]["providers"] == ["slack"]
    assert by_name["Meeting notes"]["providers"] == ["linear"]
    # The space's own connection is listed as a workspace-scoped one.
    assert {(c["provider"], c["scope"]) for c in body["connections"]} == {
        ("slack", "org"),
        ("linear", "workspace"),
    }


@requires_db
def test_a_space_i_am_not_in_is_never_listed(client, member_org, store, org_cleanup):
    """Membership, not the UI, is what hides another person's space."""
    org_id, member, cookies = member_org
    other = invite_member(f"other-{uuid.uuid4().hex[:8]}@example.com", org_id)
    _space_with_connection(org_id, other.id, name="Not mine")

    body = client.get("/schedulers/connections", cookies=cookies).json()

    assert "Not mine" not in {s["name"] for s in body["spaces"]}
    assert all(c["space_name"] != "Not mine" for c in body["connections"])


@requires_db
def test_creating_in_a_space_binds_that_spaces_connection(client, member_org):
    org_id, member, cookies = member_org
    workspace_id = _space_with_connection(org_id, member.id)

    created = client.post(
        "/schedulers",
        json={
            "provider": "linear",
            "frequency": "weekly",
            "prompt": "What moved in our board?",
            "workspace_id": workspace_id,
        },
        cookies=cookies,
    )

    assert created.status_code == 201, created.text
    assert created.json()["workspace_id"] == workspace_id
    assert created.json()["workspace_name"] == "Meeting notes"
    stored = sched_store.list_schedulers(org_id, member.id)[0]
    assert stored.workspace_id == workspace_id


@requires_db
def test_a_space_scheduler_never_falls_back_to_the_org_connection(client, member_org):
    """Slack is connected org-wide but NOT in the space: this must 400, not
    silently hand the space the company's connection."""
    org_id, member, cookies = member_org
    workspace_id = _space_with_connection(org_id, member.id)

    response = client.post(
        "/schedulers",
        json={
            "provider": "slack",
            "frequency": "weekly",
            "prompt": "What did we discuss?",
            "workspace_id": workspace_id,
        },
        cookies=cookies,
    )

    assert response.status_code == 400
    assert "that space" in response.json()["detail"]


@requires_db
def test_creating_in_someone_elses_space_is_refused(client, member_org):
    """A forged workspace_id must fail on membership, before any connection
    lookup — the same rule as every other workspace-scoped route."""
    org_id, member, cookies = member_org
    other = invite_member(f"other-{uuid.uuid4().hex[:8]}@example.com", org_id)
    workspace_id = _space_with_connection(org_id, other.id, name="Theirs")

    response = client.post(
        "/schedulers",
        json={
            "provider": "linear",
            "frequency": "weekly",
            "prompt": "peek",
            "workspace_id": workspace_id,
        },
        cookies=cookies,
    )

    assert response.status_code == 403
    assert sched_store.list_schedulers(org_id, member.id) == []


@requires_db
def test_a_drive_space_is_now_schedulable(client, member_org):
    """Drive used to be listed with an empty ``providers`` (connected but not
    schedulable). Reports read from the index now, which is what made Drive and
    Notion schedulable at all — so it must appear in BOTH lists."""
    org_id, member, cookies = member_org
    _space_with_connection(org_id, member.id, provider="google", name="Docs space")

    spaces = {s["name"]: s for s in
              client.get("/schedulers/connections", cookies=cookies).json()["spaces"]}

    assert spaces["Docs space"]["providers"] == ["google"]
    assert spaces["Docs space"]["connected"] == ["google"]


@requires_db
def test_a_space_with_no_connections_is_still_listed(client, member_org):
    """The disclosure rule that outlived the change: "Meeting notes has nothing
    connected" is a fact the user can act on, while a silently missing space
    reads as a bug. Every provider is schedulable now, so an empty
    ``providers`` means "nothing connected" rather than "nothing schedulable"."""
    org_id, member, cookies = member_org
    from app.workspaces.store import create_workspace

    create_workspace(org_id, "Empty space", member.id)

    spaces = {s["name"]: s for s in
              client.get("/schedulers/connections", cookies=cookies).json()["spaces"]}

    assert spaces["Empty space"]["providers"] == []
    assert spaces["Empty space"]["connected"] == []


@requires_db
def test_an_org_wide_report_still_has_no_workspace(client, member_org):
    """The default path must keep writing NULL, not the caller's first space."""
    _, _, cookies = member_org

    created = client.post(
        "/schedulers",
        json={"provider": "slack", "frequency": "weekly", "prompt": "What shipped?"},
        cookies=cookies,
    )

    assert created.json()["workspace_id"] is None
    assert created.json()["workspace_name"] is None


@requires_db
def test_connections_carry_the_topics_a_report_can_start_from(client, member_org):
    """The prompt field offers real channels/repos, so it must know them —
    names only, never the rest of source_config and never a token."""
    from app.auth.credentials import set_connection_config

    org_id, member, cookies = member_org
    set_connection_config(
        org_id,
        "slack",
        {
            "channel_ids": ["C1", "C2"],
            "channel_names": {"C1": "product", "C2": "eng"},
        },
    )

    body = client.get("/schedulers/connections", cookies=cookies).json()
    slack = next(c for c in body["connections"] if c["provider"] == "slack")

    # The admin's picked order is preserved — suggestions read in the order
    # someone chose the channels.
    assert slack["topics"] == ["product", "eng"]
    assert "channel_ids" not in slack and "source_config" not in slack


@requires_db
def test_linear_offers_no_topics_because_it_stores_no_subset(client, store, org_cleanup):
    """A Linear connection's scope is "whatever the token can see" — naming
    teams here would be inventing them."""
    org_id, member, cookies = _org_with_slack(store, org_cleanup, provider="linear")

    body = client.get("/schedulers/connections", cookies=cookies).json()

    assert next(c for c in body["connections"] if c["provider"] == "linear")["topics"] == []


@requires_db
def test_github_topics_are_the_authorized_repos(client, store, org_cleanup):
    from app.auth.credentials import set_connection_config

    org_id, member, cookies = _org_with_slack(store, org_cleanup, provider="github")
    set_connection_config(
        org_id,
        "github",
        {
            "installation_id": "9",
            "repository_selection": "selected",
            "repos": [{"full_name": "acme/api"}, {"full_name": "acme/web"}],
        },
    )

    body = client.get("/schedulers/connections", cookies=cookies).json()

    github = next(c for c in body["connections"] if c["provider"] == "github")
    assert github["topics"] == ["acme/api", "acme/web"]


# --------------------------------------------------------------------------
# Stored reports (the email is a link; the report lives here)
# --------------------------------------------------------------------------


def _save_report(org_id, user_id, scheduler_id, **overrides):
    from datetime import datetime, timedelta, timezone

    from app.schedulers import reports as sched_reports

    now = datetime.now(timezone.utc)
    fields = dict(
        scheduler_id=scheduler_id,
        org_id=org_id,
        user_id=user_id,
        provider="slack",
        frequency="weekly",
        prompt="What did the team discuss?",
        space_name=None,
        report_text="The team shipped billing.",
        items=[{"summary": "alice: shipped billing", "url": "https://slack/p1"}],
        notes=["Channels checked: #product."],
        window_start=now - timedelta(days=7),
        window_end=now,
    )
    fields.update(overrides)
    return sched_reports.save_report(**fields)


@requires_db
def test_a_report_is_listed_then_readable_in_full(client, member_org):
    org_id, member, cookies = member_org
    created = client.post(
        "/schedulers",
        json={
            "provider": "slack",
            "frequency": "weekly",
            "prompt": "What did the team discuss?",
        },
        cookies=cookies,
    ).json()
    saved = _save_report(org_id, member.id, created["id"])

    rows = client.get("/schedulers/reports", cookies=cookies).json()["reports"]
    assert [r["id"] for r in rows] == [saved.id]
    row = rows[0]
    # The row carries exactly the labels the list renders — title, cadence,
    # service, space — and NOT the body.
    assert row["title"] == "What did the team discuss?"
    assert (row["frequency"], row["provider"], row["space_name"]) == (
        "weekly",
        "slack",
        None,
    )
    assert "report_text" not in row

    full = client.get(f"/schedulers/reports/{saved.id}", cookies=cookies).json()
    assert full["report_text"] == "The team shipped billing."
    assert full["items"] == [
        {"summary": "alice: shipped billing", "url": "https://slack/p1"}
    ]
    assert full["notes"] == ["Channels checked: #product."]


@requires_db
def test_another_members_report_is_a_404_not_a_403(client, member_org):
    """Both scoping columns are in the query, so a guessed id is
    indistinguishable from a deleted one — nothing to learn by probing."""
    org_id, member, cookies = member_org
    other = invite_member(f"other-{uuid.uuid4().hex[:8]}@example.com", org_id)
    theirs = _save_report(org_id, other.id, None)

    assert client.get(f"/schedulers/reports/{theirs.id}", cookies=cookies).status_code == 404
    assert client.get("/schedulers/reports", cookies=cookies).json()["reports"] == []


@requires_db
def test_a_report_records_whether_the_email_actually_landed(client, member_org):
    """The report is readable either way, so "was it emailed?" must be a fact
    rather than an assumption."""
    from app.schedulers import reports as sched_reports

    org_id, member, cookies = member_org
    saved = _save_report(org_id, member.id, None)

    rows = client.get("/schedulers/reports", cookies=cookies).json()["reports"]
    assert rows[0]["delivered"] is False

    sched_reports.mark_delivered(saved.id, member.email)
    rows = client.get("/schedulers/reports", cookies=cookies).json()["reports"]
    assert rows[0]["delivered"] is True


@requires_db
def test_reports_require_a_session(client):
    assert client.get("/schedulers/reports").status_code == 401
    assert client.get(f"/schedulers/reports/{uuid.uuid4()}").status_code == 401


# --------------------------------------------------------------------------
# The service is classified, not asked
# --------------------------------------------------------------------------


@requires_db
def test_a_single_connected_source_needs_no_probe(client, member_org):
    """One source in scope is not a classification problem. Asserted separately
    from the multi-source case because it must NOT spend an embedding: this is
    the overwhelmingly common tenant."""
    _, _, cookies = member_org

    created = client.post(
        "/schedulers",
        json={"frequency": "weekly", "prompt": "What shipped?"},
        cookies=cookies,
    )
    assert created.status_code == 201, created.text
    assert created.json()["provider"] == "slack"


@requires_db
def test_the_prompt_decides_between_two_connected_sources(
    client, store, org_cleanup, monkeypatch
):
    """The whole point of the change: two sources connected, no dropdown, and
    the prompt picks.

    Only the cosine probe is stubbed — it measures embedded chunks and this org
    has none. ``_classify_provider`` itself runs for real, so this covers what
    can actually break: that the route asks the router, and writes the provider
    the router named.
    """
    org_id, member, cookies = _org_with_slack(store, org_cleanup)
    save_connection(
        org_id,
        "linear",
        OAuthTokens(
            access_token="fake-token",
            refresh_token=None,
            expires_at=None,
            external_workspace_id=f"ws-{uuid.uuid4().hex[:6]}",
        ),
    )

    from app.agent import routing

    asked: list[str] = []

    def _scores(question, org, workspace_id, candidates):
        asked.append(question)
        return {"slack": 0.31, "linear": 0.68}

    monkeypatch.setattr(routing, "_probe_scores", _scores)

    created = client.post(
        "/schedulers",
        json={"frequency": "weekly", "prompt": "what tickets are stuck?"},
        cookies=cookies,
    )
    assert created.status_code == 201, created.text
    assert created.json()["provider"] == "linear"
    assert asked == ["what tickets are stuck?"], "the prompt itself must be classified"


@requires_db
def test_an_unclassifiable_prompt_asks_instead_of_guessing(
    client, store, org_cleanup, monkeypatch
):
    """With nothing to measure, ``choose_agent`` degrades to a default AGENT
    key, which is not a provider. Guessing there would schedule the wrong
    source every week — a standing error, not a one-off bad answer — so the
    route asks for one word and names the options."""
    org_id, member, cookies = _org_with_slack(store, org_cleanup)
    save_connection(
        org_id,
        "linear",
        OAuthTokens(
            access_token="fake-token",
            refresh_token=None,
            expires_at=None,
            external_workspace_id=f"ws-{uuid.uuid4().hex[:6]}",
        ),
    )

    from app.agent import routing

    # No chunks indexed for either source: the real degradation path.
    monkeypatch.setattr(routing, "_probe_scores", lambda *a, **k: {})

    created = client.post(
        "/schedulers",
        json={"frequency": "weekly", "prompt": "how are things going"},
        cookies=cookies,
    )
    assert created.status_code == 400
    detail = created.json()["detail"]
    assert "slack" in detail and "linear" in detail


@requires_db
def test_an_explicit_provider_is_still_honoured(client, member_org):
    """The setup-chat flow supplies one from an LLM tool call, and every test
    that pins a source relies on it. Classification must be a fallback, not a
    replacement."""
    _, _, cookies = member_org

    created = client.post(
        "/schedulers",
        json={"provider": "slack", "frequency": "daily", "prompt": "anything urgent?"},
        cookies=cookies,
    )
    assert created.status_code == 201, created.text
    assert created.json()["provider"] == "slack"


@requires_db
def test_reports_list_each_schedules_latest_and_say_how_many_exist(client, member_org):
    """A busy schedule cannot push another's history off the page, and the
    list says how many runs a schedule has beyond the ones it shows."""
    from datetime import datetime, timedelta, timezone

    from app.schedulers import reports as sched_reports

    org_id, member, cookies = member_org
    busy = client.post(
        "/schedulers", json={"provider": "slack", "frequency": "daily", "prompt": "Daily digest"}, cookies=cookies
    ).json()
    quiet = client.post(
        "/schedulers", json={"provider": "slack", "frequency": "monthly", "prompt": "Monthly recap"}, cookies=cookies
    ).json()
    now = datetime.now(timezone.utc)
    _save_report(org_id, member.id, quiet["id"], prompt="Monthly recap", window_end=now - timedelta(days=40))
    for day in range(sched_reports.PER_SCHEDULE + 2):
        _save_report(org_id, member.id, busy["id"], prompt="Daily digest", window_end=now - timedelta(days=day))

    rows = client.get("/schedulers/reports", cookies=cookies).json()["reports"]
    by_schedule = {}
    for row in rows:
        by_schedule.setdefault(row["scheduler_id"], []).append(row)

    assert len(by_schedule[busy["id"]]) == sched_reports.PER_SCHEDULE
    assert {r["runs_total"] for r in by_schedule[busy["id"]]} == {sched_reports.PER_SCHEDULE + 2}
    assert [r["runs_total"] for r in by_schedule[quiet["id"]]] == [1]
    assert [r["created_at"] for r in rows] == sorted((r["created_at"] for r in rows), reverse=True)


@requires_db
def test_a_report_page_lists_every_run_of_its_schedule_and_only_its_owners(client, member_org):
    """Previous / Next on the report page: this schedule's runs, newest first;
    another schedule's never; a stranger's id is a 404, as for the report."""
    import uuid
    from datetime import datetime, timedelta, timezone

    from app.schedulers import reports as sched_reports

    org_id, member, cookies = member_org
    mine = client.post(
        "/schedulers", json={"provider": "slack", "frequency": "daily", "prompt": "Daily digest"}, cookies=cookies
    ).json()
    other = client.post(
        "/schedulers", json={"provider": "slack", "frequency": "weekly", "prompt": "Weekly recap"}, cookies=cookies
    ).json()
    now = datetime.now(timezone.utc)
    ids = [str(_save_report(org_id, member.id, mine["id"], prompt="Daily digest",
                            window_end=now - timedelta(days=d)).id) for d in range(3)]
    _save_report(org_id, member.id, other["id"], prompt="Weekly recap", window_end=now)

    got = client.get(f"/schedulers/reports/{ids[1]}/runs", cookies=cookies)
    assert got.status_code == 200, got.text
    order = [r["id"] for r in got.json()["runs"]]
    assert sorted(order) == sorted(ids) and got.json()["truncated"] is False
    assert sched_reports.list_runs(org_id, str(uuid.uuid4()), ids[0]) == ([], False)  # not theirs
    assert client.get(f"/schedulers/reports/{uuid.uuid4()}/runs", cookies=cookies).status_code == 404
    runs, cut = sched_reports.list_runs(org_id, member.id, ids[0], limit=2)
    assert [r[0] for r in runs] == order[:2] and cut is True
