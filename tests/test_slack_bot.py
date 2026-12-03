"""Ask-in-Slack: signature auth, and the channel-vs-DM scoping decision.

The scoping tests are the ones that matter. A channel reply is read by everyone
in it, so it reads every tool but only as the ROOM (`security.room`): what each
member can open. Answering as the asker would broadcast content some people in
the room cannot open, so that is a permission guarantee, not a preference.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.api import slack_events
from app.sources.slack_utils import channel_tag

SECRET = "test-slack-signing-secret"


@pytest.fixture(autouse=True)
def _no_live_room(monkeypatch):
    """A channel's room and its live talk are Slack calls (`security.room`,
    `recent_conversation`); faked here, tested in `test_slack_room.py`."""
    from app.vectorstore.base import Viewer

    monkeypatch.setattr(slack_events, "_channel_room",
                        lambda org, tok, ch: Viewer(public_only=True, channels=(ch,)))
    monkeypatch.setattr(slack_events, "_channel_conversation", lambda tok, ch, event: None)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SLACK_SIGNING_SECRET", SECRET)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-jwt-secret-do-not-use-in-prod")
    from app.api.main import create_app

    return TestClient(create_app())


def _signed(body: dict) -> tuple[bytes, dict]:
    raw = json.dumps(body).encode()
    ts = str(int(time.time()))
    sig = "v0=" + hmac.new(
        SECRET.encode(), b"v0:" + ts.encode() + b":" + raw, hashlib.sha256
    ).hexdigest()
    return raw, {"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig}


def test_unset_secret_closes_the_route(monkeypatch):
    """An unconfigured secret 404s rather than accepting unverified posts."""
    monkeypatch.delenv("SLACK_SIGNING_SECRET", raising=False)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-jwt-secret-do-not-use-in-prod")
    from app.api.main import create_app

    response = TestClient(create_app()).post("/slack/events", json={"type": "x"})
    assert response.status_code == 404


def test_rejects_a_bad_signature(client):
    response = client.post(
        "/slack/events",
        content=json.dumps({"type": "event_callback"}).encode(),
        headers={
            "X-Slack-Request-Timestamp": str(int(time.time())),
            "X-Slack-Signature": "v0=deadbeef",
        },
    )
    assert response.status_code == 401


def test_rejects_a_replayed_old_signature(client):
    """A captured request must not stay valid forever."""
    raw = json.dumps({"type": "event_callback"}).encode()
    old = str(int(time.time()) - 60 * 60)
    sig = "v0=" + hmac.new(
        SECRET.encode(), b"v0:" + old.encode() + b":" + raw, hashlib.sha256
    ).hexdigest()
    response = client.post(
        "/slack/events",
        content=raw,
        headers={"X-Slack-Request-Timestamp": old, "X-Slack-Signature": sig},
    )
    assert response.status_code == 401


def test_answers_the_url_verification_handshake(client):
    raw, headers = _signed({"type": "url_verification", "challenge": "abc123"})
    response = client.post("/slack/events", content=raw, headers=headers)
    assert response.status_code == 200
    assert response.json()["challenge"] == "abc123"


def test_ignores_its_own_messages(client, monkeypatch):
    """The bot's reply is itself a message event -- reacting would loop."""
    called = []
    monkeypatch.setattr(slack_events, "_handle", lambda *a, **_: called.append(a))
    raw, headers = _signed(
        {
            "type": "event_callback",
            "team_id": "T1",
            "event": {"type": "message", "bot_id": "B1", "text": "hi", "channel": "C1"},
        }
    )
    assert client.post("/slack/events", content=raw, headers=headers).status_code == 200
    assert called == []


def _capture_scope(monkeypatch) -> list:
    """Run ``_handle`` with every external dependency faked; record the scope."""
    seen: list = []
    monkeypatch.setattr(slack_events, "_org_for_team", lambda team: ("org-1", None))
    monkeypatch.setattr(slack_events, "get_live_connection_token", lambda *a, **k: "tok")
    monkeypatch.setattr(slack_events, "_slack_email", lambda t, u: "a@b.com")
    monkeypatch.setattr(
        slack_events,
        "get_member_by_address",
        lambda email, org_id: type("U", (), {"id": "u1", "org_id": "org-1", "email": "a@b.com"})(),
    )
    monkeypatch.setattr(slack_events, "post_message", lambda *a, **k: None)
    monkeypatch.setattr(slack_events, "_scope_for_channel", lambda *a: None)
    monkeypatch.setattr(slack_events, "_dm_scopes", lambda org, uid: [(None, "Company")])

    def _fake_answer(question, org_id, workspace_id, tags, scope_label=None, **_):
        seen.append(tags)
        return slack_events.SlackAnswer("answer")

    monkeypatch.setattr(slack_events, "_answer", _fake_answer)
    return seen


def test_channel_question_is_filtered_to_that_channel(monkeypatch):
    seen = _capture_scope(monkeypatch)
    slack_events._handle(
        {"type": "app_mention", "channel": "C123", "user": "U1", "text": "what?", "ts": "1"},
        "T1",
    )
    assert seen == [[channel_tag("C123")]]


def test_dm_searches_everything(monkeypatch):
    """A DM is private and one-to-one, so it matches the web app's scope."""
    seen = _capture_scope(monkeypatch)
    slack_events._handle(
        {
            "type": "message",
            "channel_type": "im",
            "channel": "D123",
            "user": "U1",
            "text": "what?",
            "ts": "1",
        },
        "T1",
    )
    assert seen == [None]


def test_a_person_without_an_account_is_refused(monkeypatch):
    """Never answer org-scoped content without resolving who is asking."""
    posted: list = []
    _capture_scope(monkeypatch)
    monkeypatch.setattr(slack_events, "get_member_by_address", lambda email, org_id: None)
    monkeypatch.setattr(
        slack_events, "post_message", lambda tok, ch, text, ts=None: posted.append(text)
    )
    slack_events._handle(
        {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1",
         "text": "q", "ts": "1"},
        "T1",
    )
    assert posted == [slack_events._NO_ACCOUNT]


class _Resp:
    def __init__(self, answer, chart=None):
        self.answer = answer
        self.chart = chart


def test_chart_numbers_are_printed_not_just_the_caption():
    """Slack has no canvas: a caption with no data under it reads as a non-answer."""
    text = slack_events._with_chart_values(
        _Resp(
            "Commits by author, last quarter",
            {"points": [
                {"bucket": "2026-07-01", "group": "18-sana", "series": None, "value": 12},
                {"bucket": "2026-07-01", "group": "ada", "series": None, "value": 4},
            ]},
        )
    )
    assert "Commits by author" in text
    assert "18-sana: 12" in text
    assert "ada: 4" in text
    assert "12.0" not in text


def test_a_plain_answer_is_left_alone():
    assert slack_events._with_chart_values(_Resp("25 days.")) == "25 days."


def test_an_empty_chart_falls_back_to_its_caption():
    """`points: []` means the chart ran with nothing to show -- the caption says which."""
    caption = "Nothing recorded from GitHub in this window."
    assert slack_events._with_chart_values(_Resp(caption, {"points": []})) == caption


def test_an_unconnected_channel_says_so_instead_of_refusing(monkeypatch):
    """A hedged "I couldn't find that" tells nobody the channel was never indexed."""
    posted: list = []
    _capture_scope(monkeypatch)
    monkeypatch.setattr(slack_events, "_scope_for_channel", lambda *a: slack_events._NO_SCOPE)
    monkeypatch.setattr(
        slack_events, "post_message", lambda tok, ch, text, ts=None: posted.append(text)
    )

    def _must_not_run(*a, **k):
        raise AssertionError("an unconnected channel must not reach the pipeline")

    monkeypatch.setattr(slack_events, "_answer", _must_not_run)
    slack_events._handle(
        {"type": "app_mention", "channel": "C999", "user": "U1", "text": "q", "ts": "1"},
        "T1",
    )
    assert posted == [slack_events._NOT_CONNECTED]


def test_a_dm_never_checks_channel_indexing(monkeypatch):
    """A DM has no channel to be connected -- the check must not gate it."""
    seen = _capture_scope(monkeypatch)
    monkeypatch.setattr(
        slack_events, "_scope_for_channel", lambda *a: (_ for _ in ()).throw(
            AssertionError("a DM must not resolve a channel scope")
        )
    )
    slack_events._handle(
        {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1",
         "text": "q", "ts": "1"},
        "T1",
    )
    assert seen == [None]


def test_a_retry_delivery_is_dropped(client, monkeypatch):
    """Slack retries on a missed 3s ack; the first delivery is already answering."""
    called = []
    monkeypatch.setattr(slack_events, "_handle", lambda *a, **_: called.append(a))
    raw, headers = _signed(
        {
            "type": "event_callback",
            "team_id": "T1",
            "event": {"type": "app_mention", "channel": "C1", "user": "U1",
                      "text": "q", "ts": "1"},
        }
    )
    first = client.post("/slack/events", content=raw, headers=headers)
    assert first.status_code == 200
    assert len(called) == 1

    retry = client.post(
        "/slack/events", content=raw, headers={**headers, "X-Slack-Retry-Num": "1"}
    )
    assert retry.status_code == 200
    assert len(called) == 1, "a retry must not queue a second answer"


def _capture_post(monkeypatch, *, update_ok: bool = True) -> tuple[list, list]:
    """Record posts AND edits.

    The bot posts a placeholder first and edits it into the answer, so a test
    that only records posts cannot tell "answered in the channel" from
    "answered twice".
    """
    posted: list = []
    edited: list = []
    monkeypatch.setattr(slack_events, "_org_for_team", lambda team: ("org-1", None))
    monkeypatch.setattr(slack_events, "get_live_connection_token", lambda *a, **k: "tok")
    monkeypatch.setattr(slack_events, "_slack_email", lambda t, u: "a@b.com")
    monkeypatch.setattr(
        slack_events, "get_member_by_address",
        lambda email, org_id: type("U", (), {"id": "u1", "org_id": "org-1", "email": "a@b.com"})(),
    )
    monkeypatch.setattr(slack_events, "_scope_for_channel", lambda *a: None)
    monkeypatch.setattr(slack_events, "_answer", lambda *a, **k: slack_events.SlackAnswer("the answer"))

    def _post(tok, ch, text, ts=None):
        posted.append((ch, text, ts))
        return "msg-1"

    def _update(tok, ch, ts, text):
        edited.append((ch, ts, text))
        return update_ok

    monkeypatch.setattr(slack_events, "post_message", _post)
    monkeypatch.setattr(slack_events, "update_message", _update)
    return posted, edited


def test_a_top_level_question_is_answered_in_a_thread_under_it(monkeypatch):
    """Threaded under the question, not posted into the channel.

    A grounded answer is long; several of them dropped straight into a channel
    bury whatever else people were discussing. The thread keeps the answer
    attached to the question that earned it.
    """
    posted, edited = _capture_post(monkeypatch)
    slack_events._handle(
        {"type": "app_mention", "channel": "C1", "user": "U1", "text": "q", "ts": "111"},
        "T1",
    )
    # The question's own `ts` becomes the thread the placeholder is posted in,
    # and the answer replaces that placeholder -- so the answer lands in the
    # thread, never in the channel.
    assert posted == [("C1", slack_events._SEARCHING, "111")]
    assert edited == [("C1", "msg-1", "the answer")]


def test_a_question_inside_a_thread_is_answered_in_that_thread(monkeypatch):
    """The conversation already lives there; answering outside would split it."""
    posted, edited = _capture_post(monkeypatch)
    slack_events._handle(
        {"type": "app_mention", "channel": "C1", "user": "U1", "text": "q",
         "ts": "222", "thread_ts": "111"},
        "T1",
    )
    # The PLACEHOLDER carries the thread, because it is the message that
    # becomes the answer -- posting it outside the thread would move the reply.
    assert posted == [("C1", slack_events._SEARCHING, "111")]
    assert edited == [("C1", "msg-1", "the answer")]


def test_the_answer_still_arrives_when_the_edit_fails(monkeypatch):
    """Leaving "Searching…" up and dropping a grounded answer is the worst of
    both outcomes, so a failed edit falls back to posting."""
    posted, edited = _capture_post(monkeypatch, update_ok=False)
    slack_events._handle(
        {"type": "app_mention", "channel": "C1", "user": "U1", "text": "q", "ts": "111"},
        "T1",
    )
    assert edited, "an edit was never attempted"
    # The fallback post must land in the SAME thread as the placeholder it is
    # replacing, or a failed edit moves the answer out into the channel.
    assert posted[-1] == ("C1", "the answer", "111")


def _capture_answer_scope(monkeypatch) -> list:
    """Record the (workspace_id, tags) the answer was actually run with."""
    seen: list = []
    monkeypatch.setattr(slack_events, "_org_for_team", lambda team: ("org-1", "space-1"))
    monkeypatch.setattr(slack_events, "get_live_connection_token", lambda *a, **k: "tok")
    monkeypatch.setattr(slack_events, "_slack_email", lambda t, u: "a@b.com")
    monkeypatch.setattr(
        slack_events, "get_member_by_address",
        lambda email, org_id: type("U", (), {"id": "u1", "org_id": "org-1", "email": "a@b.com"})(),
    )
    monkeypatch.setattr(slack_events, "post_message", lambda *a, **k: None)
    # The asker is in a space that connected this Slack (the gate has its own tests).
    monkeypatch.setattr(slack_events, "_in_a_slack_space", lambda org, team, uid: True)
    # Default to "no name in the question" so each test exercises the path it
    # names; the named-scope tests override this.
    monkeypatch.setattr(
        slack_events, "choose_scope", lambda org, scopes, q: slack_events._NO_MATCH
    )
    monkeypatch.setattr(
        slack_events, "_answer",
        lambda q, org, ws, tags, label=None, **_: seen.append((ws, tags, label))
        or slack_events.SlackAnswer("answer"),
    )
    return seen


def test_a_dm_defaults_to_company_when_the_asker_is_in_no_space(monkeypatch):
    """The token's scope must never decide what the answer may read."""
    seen = _capture_answer_scope(monkeypatch)
    monkeypatch.setattr(slack_events, "_dm_scopes", lambda org, uid: [(None, "Company")])
    slack_events._handle(
        {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1",
         "text": "what is the leave policy?", "ts": "1"},
        "T1",
    )
    # Space-scoped token, but the answer is org-wide and labelled Company.
    assert seen == [(None, None, "Company")]


def test_a_channel_is_answered_from_the_scope_that_indexes_it(monkeypatch):
    """A private channel connected to ONE space stays answerable in that channel.

    Without this, making the bot work in a private channel would require
    indexing it org-wide -- publishing it to the whole company.
    """
    seen = _capture_answer_scope(monkeypatch)
    monkeypatch.setattr(slack_events, "_scope_for_channel", lambda org, tag: "space-1")
    slack_events._handle(
        {"type": "app_mention", "channel": "C_PRIVATE", "user": "U1",
         "text": "what was decided?", "ts": "1"},
        "T1",
    )
    assert seen == [("space-1", [channel_tag("C_PRIVATE")], None)]


def test_an_org_wide_channel_is_answered_org_wide(monkeypatch):
    seen = _capture_answer_scope(monkeypatch)
    monkeypatch.setattr(slack_events, "_scope_for_channel", lambda org, tag: None)
    slack_events._handle(
        {"type": "app_mention", "channel": "C_PUBLIC", "user": "U1",
         "text": "q", "ts": "1"},
        "T1",
    )
    assert seen == [(None, [channel_tag("C_PUBLIC")], None)]


def test_not_found_is_distinguishable_from_org_wide():
    """`None` is a valid scope, so the sentinel cannot be `None`."""
    assert slack_events._NO_SCOPE is not None


def test_a_dm_can_reach_a_space_the_asker_belongs_to(monkeypatch):
    """A DM is the PERSON's surface: they see org-wide AND their own spaces."""
    seen = _capture_answer_scope(monkeypatch)
    monkeypatch.setattr(
        slack_events, "_dm_scopes",
        lambda org, uid: [(None, "Company"), ("ws-meet", "Meeting notes")],
    )
    monkeypatch.setattr(slack_events, "choose_scope", lambda org, scopes, q: "ws-meet")
    slack_events._handle(
        {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1",
         "text": "what did we agree on Tuesday?", "ts": "1"},
        "T1",
    )
    assert seen == [("ws-meet", None, "Meeting notes")]


def test_only_the_askers_own_scopes_are_ever_probed(monkeypatch):
    """Membership is READ, never inferred -- the probe is offered nothing else."""
    offered: list = []
    _capture_answer_scope(monkeypatch)
    monkeypatch.setattr(
        slack_events, "_dm_scopes",
        lambda org, uid: [(None, "Company"), ("ws-mine", "Mine")],
    )
    monkeypatch.setattr(
        slack_events, "choose_scope",
        lambda org, scopes, q: offered.append([sid for sid, _ in scopes]) or None,
    )
    slack_events._handle(
        {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1",
         "text": "q", "ts": "1"},
        "T1",
    )
    assert offered == [[None, "ws-mine"]]
    assert "ws-someone-else" not in offered[0]


def test_an_unmatched_probe_falls_back_to_company(monkeypatch):
    """Nothing indexed anywhere must not strand the question in a space."""
    seen = _capture_answer_scope(monkeypatch)
    monkeypatch.setattr(
        slack_events, "_dm_scopes",
        lambda org, uid: [(None, "Company"), ("ws-x", "X")],
    )
    monkeypatch.setattr(
        slack_events, "choose_scope", lambda org, scopes, q: slack_events._NO_MATCH
    )
    slack_events._handle(
        {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1",
         "text": "q", "ts": "1"},
        "T1",
    )
    assert seen == [(None, None, "Company")]


def test_the_reply_names_the_source_and_the_scope(monkeypatch):
    """"Where did this come from?" must be answerable from the message itself."""
    monkeypatch.setattr(
        slack_events, "choose_agent",
        lambda q, org, workspace_id=None, **k: type(
            "D", (), {"agent_key": "google", "chart_spec": None, "chart_refusal": None}
        )(),
    )

    class _G:
        def invoke(self, state):
            return {"response": type("R", (), {"answer": "Tuesday's notes.", "chart": None})()}

    monkeypatch.setattr("app.agent.orchestration.build_agent_graph", lambda g: _G())
    text = slack_events._answer("q", "org-1", "ws-meet", None, "Meeting notes").text
    assert text.startswith("_Google Drive · Meeting notes_\n")
    assert "Tuesday's notes." in text


def test_markdown_becomes_slack_mrkdwn():
    """Slack renders none of Markdown: asterisks and hyphens show literally."""
    out = slack_events._to_slack_mrkdwn(
        "### Key details\n- **Eligibility**: full-time only\n- Amount: Rs. 5,000\n\nPlain line."
    )
    assert "*Key details*" in out and "###" not in out
    assert "•   *Eligibility*: full-time only" in out
    assert "**" not in out
    assert "Plain line." in out


def test_a_numbered_list_and_plain_text_are_left_alone():
    text = "1. First\n2. Second\n\nJust a sentence."
    assert slack_events._to_slack_mrkdwn(text) == text


def test_words_tolerates_a_retyped_title():
    """"Meeting_note_1" must match "Meeting_notes_1" -- people retype from memory."""
    from app.agent import routing
    assert routing._words("Meeting_notes_1") == routing._words("Meeting_note_1")


def test_a_named_space_beats_the_probe(monkeypatch):
    seen = _capture_answer_scope(monkeypatch)
    monkeypatch.setattr(
        slack_events, "_dm_scopes",
        lambda org, uid: [(None, "Company"), ("ws-meet", "Meeting notes")],
    )
    monkeypatch.setattr(slack_events, "choose_scope", lambda org, scopes, q: "ws-meet")

    slack_events._handle(
        {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1",
         "text": "what should I know from Meeting_note_1?", "ts": "1"},
        "T1",
    )
    assert seen == [("ws-meet", None, "Meeting notes")]


def test_an_ambiguous_name_falls_through_to_the_probe(monkeypatch):
    """Two scopes matching resolves to NEITHER: the wrong space beats no space."""
    seen = _capture_answer_scope(monkeypatch)
    monkeypatch.setattr(
        slack_events, "_dm_scopes",
        lambda org, uid: [(None, "Company"), ("ws-a", "A"), ("ws-b", "B")],
    )
    monkeypatch.setattr(
        slack_events, "choose_scope", lambda org, scopes, q: slack_events._NO_MATCH
    )
    monkeypatch.setattr(slack_events, "choose_scope", lambda org, scopes, q: "ws-b")
    slack_events._handle(
        {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1",
         "text": "q", "ts": "1"},
        "T1",
    )
    assert seen == [("ws-b", None, "B")]


def test_counts_never_render_with_a_decimal_point():
    """SQL returns floats; "2.0 issues" is not a more precise count, just wrong."""
    text = slack_events._with_chart_values(
        _Resp("Where the work sits by state",
              {"points": [{"bucket": "b", "group": "Backlog", "value": 2.0},
                          {"bucket": "b", "group": "Done", "value": 3.0}]})
    )
    assert "Backlog: 2" in text and "2.0" not in text
    assert "Done: 3" in text and "3.0" not in text


def test_a_genuinely_fractional_value_keeps_its_decimals():
    text = slack_events._with_chart_values(
        _Resp("Average", {"points": [{"bucket": "b", "group": "Mean", "value": 2.5}]})
    )
    assert "Mean: 2.5" in text


# -- where the answer lands ---------------------------------------------------
#
# Two surfaces, two rules, and the asymmetry is the point. A CHANNEL answer is
# long and would bury the conversation people were already having, so it goes
# in a thread. A DM has nothing to bury -- the conversation IS the bot -- so a
# thread there only adds a "1 reply" link to click before you can read your own
# answer, which is exactly the cost the original in-channel rule named.


def test_a_dm_is_answered_in_the_chat_not_in_a_thread(monkeypatch):
    posted, edited = _capture_post(monkeypatch)
    slack_events._handle(
        {"type": "message", "channel": "D1", "user": "U1", "text": "q",
         "ts": "111", "channel_type": "im"},
        "T1",
    )
    # `thread_ts=None` -> the placeholder (and so the answer it becomes) lands
    # in the DM itself.
    assert posted == [("D1", slack_events._SEARCHING, None)]
    assert edited == [("D1", "msg-1", "the answer")]


def test_a_dm_asked_inside_a_thread_stays_in_that_thread(monkeypatch):
    """An existing thread wins on BOTH surfaces: answering outside it drops the
    reply somewhere the asker is not looking."""
    posted, edited = _capture_post(monkeypatch)
    slack_events._handle(
        {"type": "message", "channel": "D1", "user": "U1", "text": "q",
         "ts": "222", "thread_ts": "111", "channel_type": "im"},
        "T1",
    )
    assert posted == [("D1", slack_events._SEARCHING, "111")]


def test_an_app_mention_without_channel_type_still_threads(monkeypatch):
    """`channel_type` is absent on a channel `app_mention`, so anything not
    EXPLICITLY a DM keeps threading -- burying a channel is the cost that
    motivated threading, so that is the safe default."""
    posted, _ = _capture_post(monkeypatch)
    slack_events._handle(
        {"type": "app_mention", "channel": "C1", "user": "U1", "text": "q", "ts": "111"},
        "T1",
    )
    assert posted == [("C1", slack_events._SEARCHING, "111")]


@pytest.mark.parametrize("payload", [
    "<https://evil.test/?d=secret|click here to reauthenticate>",
    "<!channel> urgent",
    "<!here>",
    "<@U123> please approve",
])
def test_model_text_cannot_carry_slack_markup(payload):
    """In mrkdwn these are a disguised link and mass pings; escaped they are text."""
    out = slack_events._to_slack_mrkdwn(f"Answer. {payload}")
    assert "<" not in out and ">" not in out
    assert "&lt;" in out


def test_ampersand_is_escaped_first_so_nothing_double_decodes():
    assert slack_events._to_slack_mrkdwn("R&D and &lt;x&gt;") == "R&amp;D and &amp;lt;x&amp;gt;"


# --------------------------------------------------------------------------
# Charts in Slack: a DM charts what the asker can open, a channel only itself
# --------------------------------------------------------------------------


def _capture_choose(monkeypatch) -> list:
    seen = []

    def choose(q, org, workspace_id=None, **kwargs):
        seen.append(kwargs)
        return type("D", (), {"agent_key": "insights", "chart_spec": None,
                              "chart_refusal": "no"})()

    monkeypatch.setattr(slack_events, "choose_agent", choose)

    class _G:
        def invoke(self, state):
            return {"response": type("R", (), {"answer": "no", "chart": None})()}

    monkeypatch.setattr("app.agent.orchestration.build_agent_graph", lambda g: _G())
    return seen


def test_a_dm_chart_is_routed_with_the_askers_access(monkeypatch):
    """Without the viewer, Chart mode offered no document table and read no
    paragraph, so every document chart in a DM was refused."""
    from app.vectorstore.base import Viewer

    seen = _capture_choose(monkeypatch)
    viewer = Viewer(email="ada@example.com")
    slack_events._answer("chart revenue by quarter", "org-1", None, None, "Company",
                         viewer=viewer)
    assert seen[0]["viewer"] is viewer and seen[0]["chart_from_words"] is True


def test_a_chart_ask_in_a_channel_charts_any_tool_as_its_room(monkeypatch):
    """Linear tickets by team, Drive figures... asked in a channel: any connector,
    as the ROOM, with the channel named so "this channel" still means it."""
    asked = []

    def choose(q, org, workspace_id=None, **kwargs):
        asked.append((q, kwargs))
        return type("D", (), {"agent_key": "insights", "chart_spec": None,
                              "chart_refusal": "no"})()

    _capture_choose(monkeypatch)
    monkeypatch.setattr(slack_events, "choose_agent", choose)
    monkeypatch.setattr(slack_events, "_asks_for_chart", lambda q: True)
    monkeypatch.setattr(slack_events, "_naming_channel", lambda q, *a: f"{q} (in #eng)")
    slack_events._answer("chart tickets per team", "org-1", None, [channel_tag("C9")],
                         None, viewer=None, channel_id="C9")
    question, kwargs = asked[0]
    assert question == "chart tickets per team (in #eng)"
    assert kwargs["chart_mode"] is True and "channel_tag" not in kwargs
    # The room's viewer, never the asker's.
    assert kwargs["viewer"].public_only and kwargs["viewer"].channels == ("C9",)


def test_a_channel_question_reads_every_tool_as_its_room(monkeypatch):
    """A channel question is routed like a DM (Linear, Drive, Notion, GitHub...),
    but as the ROOM: what every member can open, never the asker's own access."""
    from app.vectorstore.base import Viewer

    seen = _capture_choose(monkeypatch)
    monkeypatch.setattr(slack_events, "_asks_for_chart", lambda q: False)
    monkeypatch.setattr(slack_events, "_connected_plan", lambda *a: None)
    room = Viewer(public_only=True, channels=("C9",), room=("doc:1",), room_members=("a@b.com",))
    slack_events._answer("summarise this and the Linear ticket", "org-1", None,
                         [channel_tag("C9")], None, viewer=room, channel_id="C9")
    assert seen[0]["viewer"] is room
    assert seen[0]["chart_from_words"] is False  # a channel charts only itself


def test_a_channel_never_answers_as_the_asker(monkeypatch):
    """Anything but this channel's room is replaced before routing."""
    from app.vectorstore.base import Viewer

    seen = _capture_choose(monkeypatch)
    monkeypatch.setattr(slack_events, "_asks_for_chart", lambda q: False)
    monkeypatch.setattr(slack_events, "_connected_plan", lambda *a: None)
    for wrong in (Viewer(email="ada@acme.com"),
                  Viewer(public_only=True, channels=("C1",), room=("doc:1",))):
        slack_events._answer("q", "org-1", None, [channel_tag("C9")], None,
                             viewer=wrong, channel_id="C9")
    for kwargs in seen:
        assert kwargs["viewer"].acl() == ["channel:c9"]


def test_the_channel_talk_joins_the_answer_like_an_attached_file(monkeypatch):
    from app.vectorstore.base import Viewer

    _capture_choose(monkeypatch)
    monkeypatch.setattr(slack_events, "_asks_for_chart", lambda q: False)
    monkeypatch.setattr(slack_events, "_connected_plan", lambda *a: None)
    got = {}

    class _Pipe:
        def answer(self, question, org_id, **kw):
            got.update(kw)
            from app.rag.pipeline import RagResult
            return RagResult(answer="summary", answered=True, source="linear", sources=[])

    monkeypatch.setattr("app.api.chat_stream._agent_getters",
                        lambda: {"insights": lambda: type("A", (), {"pipeline": _Pipe()})()})
    room = Viewer(public_only=True, channels=("C9",))
    talk = ("this Slack thread", "<@U1>: ship friday?", False)
    reply = slack_events._answer("summarise this", "org-1", None, [channel_tag("C9")], None,
                                 viewer=room, channel_id="C9", conversation=talk)
    assert got["attachments"] == [talk] and got["viewer"] is room
    assert "summary" in reply.text


def test_a_dm_chart_tries_the_askers_other_spaces(monkeypatch):
    """Company-wide had no chart for this; the asker's Finance space does.
    A DM charts whatever the asker can open, like picking the space in the app."""
    tried = []

    def choose(q, org, workspace_id=None, **kwargs):
        tried.append(workspace_id)
        spec = None if workspace_id != "ws-fin" else type("S", (), {})()
        return type("D", (), {"agent_key": "insights", "chart_spec": spec,
                              "reason": "chart" if spec else "chart-refuse",
                              "chart_refusal": None if spec else "no"})()

    monkeypatch.setattr(slack_events, "choose_agent", choose)
    monkeypatch.setattr(slack_events, "spec_to_dict", lambda spec: {"metric": "x"})
    states = []

    class _G:
        def invoke(self, state):
            states.append(state)
            return {"response": type("R", (), {"answer": "Budget", "chart": None})()}

    monkeypatch.setattr("app.agent.orchestration.build_agent_graph", lambda g: _G())
    reply = slack_events._answer(
        "chart the budget", "org-1", None, None, "Company",
        other_scopes=[("ws-eng", "Engineering"), ("ws-fin", "Finance")],
    )
    assert tried == [None, "ws-eng", "ws-fin"]
    assert states[0]["workspace_id"] == "ws-fin"
    assert "· Finance_" in reply.text


def test_a_dm_answer_that_is_not_a_chart_never_tries_other_spaces(monkeypatch):
    tried = []

    def choose(q, org, workspace_id=None, **kwargs):
        tried.append(workspace_id)
        return type("D", (), {"agent_key": "notion", "chart_spec": None,
                              "reason": "best-match", "chart_refusal": None})()

    monkeypatch.setattr(slack_events, "choose_agent", choose)

    class _G:
        def invoke(self, state):
            return {"response": type("R", (), {"answer": "a", "chart": None})()}

    monkeypatch.setattr("app.agent.orchestration.build_agent_graph", lambda g: _G())
    slack_events._answer("what is the leave policy?", "org-1", None, None, "Company",
                         other_scopes=[("ws-eng", "Engineering")])
    assert tried == [None]


def test_a_reply_that_is_not_a_missing_chart_is_not_logged(monkeypatch):
    """"Chart mode only builds charts" is not a gap of either kind."""
    logged = []
    monkeypatch.setattr(slack_events, "record_gap", lambda **k: logged.append(k))
    monkeypatch.setattr(slack_events, "choose_agent", lambda q, org, **k: type(
        "D", (), {"agent_key": "insights", "chart_spec": None, "chart_refusal": "words",
                  "reason": "chart-mode-text-question"})())

    class _G:
        def invoke(self, state):
            return {"response": type("R", (), {"answer": "words", "chart": None,
                                               "grounded": False})()}

    monkeypatch.setattr("app.agent.orchestration.build_agent_graph", lambda g: _G())
    slack_events._answer("what is our leave policy?", "org-1", None, None, "Company")
    assert logged == []


def test_a_dm_chart_links_to_the_interactive_chart_in_the_web_app(monkeypatch):
    """Slack cannot run a chart, so the picture carries a link that re-asks the
    question in the web app's Chart mode, as whoever clicks it."""
    from app.api.slack_events import _interactive_link

    monkeypatch.setenv("FRONTEND_URL", "https://hand-book.vercel.app/")
    link = _interactive_link("Chart tickets per month & by team", None)
    assert link == ("\n<https://hand-book.vercel.app/chat?mode=chart&q=Chart%20tickets%20per%20month"
                    "%20%26%20by%20team|Open interactive chart>")
    assert "/workspaces/ws-1/ask?mode=chart" in _interactive_link("q", "ws-1")
    monkeypatch.delenv("FRONTEND_URL")
    assert _interactive_link("q", None) == ""


def test_a_channel_chart_link_names_the_channel_for_the_web_app(monkeypatch):
    """"This channel" means nothing in the web app, so the link's question
    names the channel it was asked in; an unknown name leaves it as asked."""
    from app.api import slack_events

    monkeypatch.setattr("app.agent.slack_agent._channel_names_for",
                        lambda org, ws: {"C1": "rag-updates"})
    assert slack_events._naming_channel("chart this channel", "o", "ws", "C1") == (
        "chart this channel (in #rag-updates)")
    assert slack_events._naming_channel("chart this channel", "o", "ws", "C2") == (
        "chart this channel")


def test_the_mention_that_addresses_the_bot_is_not_part_of_the_question(monkeypatch):
    """The leading "<@U…>" reached the model and the web link's question; a
    mention later in the sentence is what was asked and stays."""
    _capture_scope(monkeypatch)
    asked: list = []
    monkeypatch.setattr(slack_events, "_answer",
                        lambda q, *a, **k: asked.append(q) or slack_events.SlackAnswer("a"))
    slack_events._handle({"type": "app_mention", "channel": "C1", "user": "U1", "ts": "1",
                          "text": "<@UBOT1> chart commits by <@U22>"}, "T1")
    assert asked == ["chart commits by <@U22>"]


def test_a_space_only_slack_answers_dms_for_that_spaces_members_only(monkeypatch):
    """Like every connector, a space's Slack serves its members; only a
    company-wide connection opens DMs to the whole company."""
    seen = _capture_answer_scope(monkeypatch)
    said = []
    monkeypatch.setattr(slack_events, "post_message", lambda tok, ch, text, ts=None, **k: said.append(text))
    monkeypatch.setattr(slack_events, "_dm_scopes", lambda org, uid: [(None, "Company")])
    monkeypatch.setattr(slack_events, "_in_a_slack_space", lambda org, team, uid: False)
    dm = {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1", "text": "q", "ts": "1"}
    slack_events._handle(dm, "T1")
    assert seen == [] and said == [slack_events._NO_DM_ACCESS]   # nothing read, nothing drafted

    # A company-wide connection (no space on the token) answers anyone in the company.
    monkeypatch.setattr(slack_events, "_org_for_team", lambda team: ("org-1", None))
    slack_events._handle(dm, "T1")
    assert seen == [(None, None, "Company")]


def _receipts(monkeypatch) -> set:
    """Slack event receipts in memory, as the table would keep them."""
    seen: set = set()

    def first(event_id, *_args):
        if event_id in seen:
            return False
        seen.add(event_id)
        return True

    monkeypatch.setattr(slack_events, "_first_delivery", first)
    return seen


def _mention(event_id: str, **extra) -> dict:
    return {
        "type": "event_callback", "team_id": "T1", "event_id": event_id,
        "event": {"type": "app_mention", "channel": "C1", "user": "U1", "text": "q", "ts": "1"},
        **extra,
    }


def test_a_resend_is_answered_when_the_original_never_arrived(client, monkeypatch):
    """A cold start can lose the first delivery; dropping every resend lost the question."""
    _receipts(monkeypatch)
    called = []
    monkeypatch.setattr(slack_events, "_handle", lambda *a, **_: called.append(a))
    raw, headers = _signed(_mention("Ev1"))
    client.post("/slack/events", content=raw, headers={**headers, "X-Slack-Retry-Num": "1"})
    assert len(called) == 1


def test_a_resend_of_an_answered_event_is_ignored(client, monkeypatch):
    _receipts(monkeypatch)
    called = []
    monkeypatch.setattr(slack_events, "_handle", lambda *a, **_: called.append(a))
    raw, headers = _signed(_mention("Ev2"))
    client.post("/slack/events", content=raw, headers=headers)
    client.post("/slack/events", content=raw, headers={**headers, "X-Slack-Retry-Num": "1"})
    client.post("/slack/events", content=raw, headers={**headers, "X-Slack-Retry-Num": "2"})
    assert len(called) == 1, "one message, one answer"


def test_without_receipts_every_resend_is_still_dropped(client, monkeypatch):
    """If the table cannot be written, never risk answering twice."""
    monkeypatch.setattr(slack_events, "_first_delivery", lambda event_id, *_a: None)
    called = []
    monkeypatch.setattr(slack_events, "_handle", lambda *a, **_: called.append(a))
    raw, headers = _signed(_mention("Ev3"))
    client.post("/slack/events", content=raw, headers={**headers, "X-Slack-Retry-Num": "1"})
    assert called == []


def test_a_late_message_is_answered_with_thanks_for_waiting(client, monkeypatch):
    import time as _time

    _receipts(monkeypatch)
    waited = []
    monkeypatch.setattr(slack_events, "_handle", lambda *a, **k: waited.append(k.get("waited")))
    late, headers = _signed(_mention("Ev4", event_time=int(_time.time()) - 60))
    client.post("/slack/events", content=late, headers=headers)
    prompt, headers = _signed(_mention("Ev5", event_time=int(_time.time())))
    client.post("/slack/events", content=prompt, headers=headers)
    assert waited == [True, False]
    assert slack_events._SEARCHING_LATE.startswith("_Thank you for your patience")


def test_a_hidden_private_repo_links_to_the_account_page(monkeypatch):
    """The web chat's "Link your GitHub account" button, as a Slack link."""
    from app.api.slack_events import _account_link

    monkeypatch.setenv("FRONTEND_URL", "https://hand-book.vercel.app/")
    assert _account_link() == "\n<https://hand-book.vercel.app/account|Link your GitHub account>"
    monkeypatch.delenv("FRONTEND_URL")
    assert _account_link() == ""


def test_a_github_answer_in_a_channel_reads_the_conversation_too(monkeypatch):
    """"Summarise this thread and the PR": GitHub's live read and the talk, together."""
    from app.vectorstore.base import Viewer

    _capture_choose(monkeypatch)
    monkeypatch.setattr(slack_events, "_asks_for_chart", lambda q: False)
    monkeypatch.setattr(slack_events, "_connected_plan", lambda *a: None)
    monkeypatch.setattr(slack_events, "choose_agent", lambda q, org, **k: type(
        "D", (), {"agent_key": "github", "chart_spec": None, "chart_refusal": None})())
    got = {}

    class _GitHub:
        def answer(self, question, org_id, **kw):
            got.update(kw)
            from app.agent.base import AgentResponse
            return AgentResponse(answer="PR 12 adds retries; the thread agreed to ship Friday.",
                                 grounded=True, source="github", citations=[])

    monkeypatch.setattr("app.api.chat_stream._agent_getters", lambda: {"github": lambda: _GitHub()})
    room = Viewer(public_only=True, channels=("C9",))
    reply = slack_events._answer(
        "summarise this and PR 12", "org-1", None, [channel_tag("C9")], None, viewer=room,
        channel_id="C9", conversation=("this Slack thread", "<@U1>: ship PR 12 friday?", False))
    assert got["conversation"] == "<@U1>: ship PR 12 friday?" and got["viewer"] is room
    assert "Friday" in reply.text


def test_a_refusal_keeps_what_the_thread_answers_and_says_what_is_missing(monkeypatch):
    """Routed to a tool that cannot answer, the reply was only its refusal, and
    the thread already read was dropped."""
    from app.agent.base import AgentResponse
    from app.rag.pipeline import RagResult
    from app.vectorstore.base import Viewer

    _capture_choose(monkeypatch)
    monkeypatch.setattr(slack_events, "_asks_for_chart", lambda q: False)
    monkeypatch.setattr(slack_events, "_connected_plan", lambda *a: None)
    refusal = ("I found something in Google Drive that looks like it answers this, but not "
               "everyone in this channel can open it, so I can't use it here.")
    monkeypatch.setattr(slack_events, "_with_conversation", lambda *a: AgentResponse(
        answer=refusal, grounded=False, source="none", citations=[], access_restricted=True))

    class _Policy:
        def answer_from_conversation(self, question, title, text, **kw):
            return RagResult(answer="The thread agreed to fix ENG-2 first and ship Friday.",
                             answered=True, source="policy", sources=[])

    monkeypatch.setattr("app.api.chat_stream._agent_getters", lambda: {
        "policy": lambda: type("A", (), {"pipeline": _Policy()})()})
    reply = slack_events._answer(
        "Summarise this thread and what the rag-engine repo does", "org-1", None,
        [channel_tag("C9")], None, viewer=Viewer(public_only=True, channels=("C9",)),
        channel_id="C9", conversation=("this Slack thread", "<@U1>: fix ENG-2 first", False))
    assert reply.text.startswith("The thread agreed to fix ENG-2 first")
    assert f"About the rest of your question: {refusal}" in reply.text


def test_a_thread_that_answers_nothing_leaves_the_refusal_alone(monkeypatch):
    from app.agent.base import AgentResponse
    from app.rag.pipeline import RagResult

    refused = AgentResponse(answer="I couldn't find that.", grounded=False, source="none",
                            citations=[])

    class _Policy:
        def answer_from_conversation(self, *a, **kw):
            return RagResult(answer="I don't know.", answered=False, source="none", sources=[])

    monkeypatch.setattr("app.api.chat_stream._agent_getters", lambda: {
        "policy": lambda: type("A", (), {"pipeline": _Policy()})()})
    assert slack_events._thread_and_the_rest("q", "o", ("t", "x", False), refused) is refused
