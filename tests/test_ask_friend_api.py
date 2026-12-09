"""The Ask a friend routes: only the asker's own refused turn, only a member of
the chat's scope, one colleague per turn, private content only with the tick,
the note the asker checked is what is sent (Slack as the asker), a failed
delivery can be sent again, and a reply reaches the bell until opened."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.askfriend import service, slack_link
from app.askfriend.deliver import DeliveryError, DeliveryUnknown, SlackSent
from app.memory.conversations import record_ask_friend_reply
from app.auth import create_admin, create_session_token
from app.workspaces.store import create_workspace
from .ask_friend_support import add_turn, make_conversation, make_org, make_user, turn_meta
from .conftest import requires_db

pytestmark = requires_db


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-jwt-secret-do-not-use-in-prod")
    monkeypatch.setenv("EMAIL_SENDER", "console")


@pytest.fixture
def client():
    from app.api.main import create_app

    return TestClient(create_app())


@pytest.fixture
def world(org_cleanup, monkeypatch):
    """Asker A (with a refused turn), colleague B in the same company, and fakes
    for the model and delivery that record what was sent."""
    org = make_org()
    org_cleanup.append(org)
    asker = create_admin(f"a-{uuid.uuid4().hex[:8]}@example.com", org)
    b = make_user(org, name="Priya Shah")
    cid = make_conversation(org, asker.id)
    add_turn(cid, org, "What does bench-sandbox do?", "I couldn't find that.",
             meta={"source": "github", "ask_friend": True})
    sent: list[tuple] = []
    monkeypatch.setattr(service, "_summary", lambda turns, question, model, session, asker_name="": "S")
    monkeypatch.setattr(service, "company_slack", lambda org_id, ws: True)
    monkeypatch.setattr(slack_link, "user_token", lambda org_id, user_id: ("xoxp", "T1", "U_ME"))
    monkeypatch.setattr(service, "lookup_user_id", lambda token, email: "U1")

    def slack(token, email, text, *, key):
        sent.append(("slack", token, email, text))
        return SlackSent("D9", "5.0", "U_B")
    monkeypatch.setattr(service, "send_slack", slack)
    monkeypatch.setattr(service, "send_email", lambda *a: sent.append(("email", *a)))
    return {"org": org, "asker": asker, "b": b, "cid": cid, "sent": sent,
            "cookies": {"session": create_session_token(asker)}}


def _body(w, **over):
    body = {"conversation_id": w["cid"], "question": "What does bench-sandbox do?",
            "recipient_user_id": w["b"], "via": "slack", "approve_private": False,
            "note": "My note"}
    body.update(over)
    return body


def test_people_lists_scope_members_without_asker(client, world):
    r = client.get("/ask-friend/people", cookies=world["cookies"])
    assert r.status_code == 200
    assert [p["name"] for p in r.json()["people"]] == ["Priya Shah"]


def test_people_falls_back_to_email_when_no_display_name(client, world):
    email = f"nn-{uuid.uuid4().hex[:6]}@example.com"
    make_user(world["org"], email=email)
    names = [p["name"] for p in client.get("/ask-friend/people", cookies=world["cookies"]).json()["people"]]
    assert email in names


def test_check_reports_slack_and_privacy(client, world):
    r = client.post("/ask-friend/check", json=_body(world), cookies=world["cookies"])
    assert r.json() == {"needs_approval": False, "slack": "ready"}


def test_check_asks_to_connect_slack_when_not_signed_in(client, world, monkeypatch):
    monkeypatch.setattr(slack_link, "user_token", lambda org_id, user_id: None)
    assert client.post("/ask-friend/check", json=_body(world), cookies=world["cookies"]).json()["slack"] == "connect"
    r = client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"])
    assert r.status_code == 409 and r.json()["detail"] == "slack_connect" and world["sent"] == []


def test_check_without_company_slack_is_off(client, world, monkeypatch):
    monkeypatch.setattr(service, "company_slack", lambda org_id, ws: False)
    assert client.post("/ask-friend/check", json=_body(world), cookies=world["cookies"]).json()["slack"] == "off"


def test_draft_returns_the_note_and_question(client, world):
    r = client.post("/ask-friend/draft", json=_body(world), cookies=world["cookies"])
    assert r.status_code == 200
    assert r.json() == {"note": "S", "question": "What does bench-sandbox do?"}
    assert world["sent"] == []  # a draft sends nothing


def test_draft_after_sending_is_409(client, world):
    assert client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"]).status_code == 200
    r = client.post("/ask-friend/draft", json=_body(world), cookies=world["cookies"])
    assert r.status_code == 409 and r.json()["detail"] == "already_sent"


def test_send_by_slack_sends_the_checked_note_as_the_asker(client, world):
    r = client.post("/ask-friend/send", json=_body(world, note="  My edited note  "), cookies=world["cookies"])
    assert r.status_code == 200 and r.json()["sent"]["to_name"] == "Priya Shah"
    kind, token, _email, text = world["sent"][0]
    assert kind == "slack" and token == "xoxp"  # the asker's own token, not the bot's
    assert text.startswith("My edited note\n\n*Question:* What does bench-sandbox do?")
    record = turn_meta(world["cid"])["ask_friend_sent"]
    assert record["via"] == "slack" and record["dm"] == "T1:D9"
    assert record["to_slack"] == "U_B" and record["after"] == "5.0"


@pytest.mark.parametrize("note", ["", "   ", "x" * 4001, None])
def test_send_needs_a_note(client, world, note):
    r = client.post("/ask-friend/send", json=_body(world, note=note), cookies=world["cookies"])
    assert r.status_code == 422 and world["sent"] == []


def test_reply_reaches_the_bell_until_opened(client, world):
    assert client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"]).status_code == 200
    assert client.get("/ask-friend/replies", cookies=world["cookies"]).json()["items"] == []
    assert record_ask_friend_reply(conversation_id=world["cid"], org_id=world["org"],
                                   user_id=world["asker"].id, turn_index=0,
                                   link="https://x.slack.com/archives/D9/p6")
    items = client.get("/ask-friend/replies", cookies=world["cookies"]).json()["items"]
    assert len(items) == 1 and items[0]["title"] == "Priya Shah replied to your question"
    assert items[0]["href"] == "https://x.slack.com/archives/D9/p6"
    assert items[0]["ref"] == {"conversation_id": world["cid"], "turn_index": 0}
    bell = client.get("/notifications", cookies=world["cookies"]).json()["items"]
    assert any(i["kind"] == "reply" for i in bell)
    assert client.post("/ask-friend/seen", json=items[0]["ref"], cookies=world["cookies"]).status_code == 200
    assert client.get("/ask-friend/replies", cookies=world["cookies"]).json()["items"] == []


def test_someone_else_cannot_mark_or_see_a_reply(client, world):
    client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"])
    record_ask_friend_reply(conversation_id=world["cid"], org_id=world["org"],
                            user_id=world["asker"].id, turn_index=0, link=None)
    other = {"session": create_session_token(create_admin(f"o-{uuid.uuid4().hex[:8]}@example.com", world["org"]))}
    assert client.get("/ask-friend/replies", cookies=other).json()["items"] == []
    client.post("/ask-friend/seen", json={"conversation_id": world["cid"], "turn_index": 0}, cookies=other)
    items = client.get("/ask-friend/replies", cookies=world["cookies"]).json()["items"]
    assert len(items) == 1 and items[0]["action"] == "Open the chat"


def test_send_to_non_member_of_space_is_403(client, world):
    ws = create_workspace(world["org"], f"s-{uuid.uuid4().hex[:6]}", world["asker"].id)
    cid = make_conversation(world["org"], world["asker"].id, ws)
    add_turn(cid, world["org"], "q?", "no", meta={"source": "x", "ask_friend": True})
    r = client.post("/ask-friend/send", json=_body(world, conversation_id=cid, question="q?", workspace_id=ws),
                    cookies=world["cookies"])
    assert r.status_code == 403 and world["sent"] == []


def test_send_on_answered_turn_is_404(client, world):
    add_turn(world["cid"], world["org"], "leave?", "4 weeks", meta={"source": "notion"})
    r = client.post("/ask-friend/send", json=_body(world, question="leave?"), cookies=world["cookies"])
    assert r.status_code == 404


def test_someone_elses_conversation_is_404(client, world):
    other = create_admin(f"o-{uuid.uuid4().hex[:8]}@example.com", world["org"])
    r = client.post("/ask-friend/send", json=_body(world), cookies={"session": create_session_token(other)})
    assert r.status_code == 404


def test_private_without_approval_is_409(client, world, monkeypatch):
    monkeypatch.setattr(service, "needs_approval", lambda *a: True)
    r = client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"])
    assert r.status_code == 409 and r.json()["detail"] == "approval_required" and world["sent"] == []


def test_private_with_approval_sends(client, world, monkeypatch):
    monkeypatch.setattr(service, "needs_approval", lambda *a: True)
    r = client.post("/ask-friend/send", json=_body(world, via="email", approve_private=True), cookies=world["cookies"])
    assert r.status_code == 200 and world["sent"][0][0] == "email"


def test_slack_unavailable_is_409(client, world, monkeypatch):
    monkeypatch.setattr(service, "lookup_user_id", lambda token, email: None)
    r = client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"])
    assert r.status_code == 409 and r.json()["detail"] == "slack_absent"


def test_second_send_for_same_turn_is_409(client, world):
    assert client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"]).status_code == 200
    r = client.post("/ask-friend/send", json=_body(world, via="email"), cookies=world["cookies"])
    assert r.status_code == 409 and r.json()["detail"] == "already_sent" and len(world["sent"]) == 1


def test_failed_delivery_can_be_retried_by_email(client, world, monkeypatch):
    def fail(*a, **k):
        raise DeliveryError("down")
    monkeypatch.setattr(service, "send_slack", fail)
    r = client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"])
    assert r.status_code == 502 and r.json()["detail"] == "delivery_failed"
    assert "ask_friend_sent" not in turn_meta(world["cid"])
    r = client.post("/ask-friend/send", json=_body(world, via="email"), cookies=world["cookies"])
    assert r.status_code == 200


def test_daily_cap_refuses(client, world, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ASK_FRIEND_PER_DAY", "1")
    add_turn(world["cid"], world["org"], "second?", "no", meta={"source": "x", "ask_friend": True})
    assert client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"]).status_code == 200
    r = client.post("/ask-friend/send", json=_body(world, question="second?"), cookies=world["cookies"])
    assert r.status_code == 429


def test_refused_then_deep_answered_can_still_be_sent(client, world):
    """Ask refused, Deep answered the same question: the refused turn is sendable."""
    add_turn(world["cid"], world["org"], "What does bench-sandbox do?", "It is a sandbox.",
             meta={"source": "github"})
    r = client.post("/ask-friend/send", json=_body(world, turn_index=0), cookies=world["cookies"])
    assert r.status_code == 200
    assert "ask_friend_sent" not in (turn_meta(world["cid"]) or {})  # the newest turn is untouched


def test_turn_index_must_be_a_refused_turn(client, world):
    add_turn(world["cid"], world["org"], "What does bench-sandbox do?", "It is a sandbox.",
             meta={"source": "github"})
    r = client.post("/ask-friend/send", json=_body(world, turn_index=1), cookies=world["cookies"])
    assert r.status_code == 404


def test_unexpected_error_releases_the_claim(client, world, monkeypatch):
    def crash(*a, **k):
        raise RuntimeError("bug")
    monkeypatch.setattr(service, "send_slack", crash)
    r = client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"])
    assert r.status_code == 502
    assert "ask_friend_sent" not in turn_meta(world["cid"])


def test_record_says_sending_until_delivered(client, world, monkeypatch):
    seen = {}
    def slack(*a, **k):
        seen["status"] = turn_meta(world["cid"])["ask_friend_sent"]["status"]
        seen["key"] = k.get("key")
        return SlackSent("D9", "5.0", "U_B")
    monkeypatch.setattr(service, "send_slack", slack)
    r = client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"])
    assert r.json()["sent"]["status"] == "sent" and seen["status"] == "sending"
    assert seen["key"] == f"{world['cid']}:0"
    assert turn_meta(world["cid"])["ask_friend_sent"]["status"] == "sent"


def test_unknown_outcome_is_kept_and_said(client, world, monkeypatch):
    def unknown(*a, **k):
        raise DeliveryUnknown("no answer")
    monkeypatch.setattr(service, "send_slack", unknown)
    r = client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"])
    assert r.status_code == 200 and r.json()["sent"]["status"] == "unknown"
    assert turn_meta(world["cid"])["ask_friend_sent"]["status"] == "unknown"
    # never retried by accident…
    r = client.post("/ask-friend/send", json=_body(world, via="email"), cookies=world["cookies"])
    assert r.status_code == 409 and r.json()["detail"] == "already_sent"
    # …only when the asker says so
    r = client.post("/ask-friend/send", json=_body(world, via="email", confirm_resend=True), cookies=world["cookies"])
    assert r.status_code == 200 and r.json()["sent"]["status"] == "sent"


def test_confirm_resend_does_not_resend_a_delivered_note(client, world):
    assert client.post("/ask-friend/send", json=_body(world), cookies=world["cookies"]).status_code == 200
    r = client.post("/ask-friend/send", json=_body(world, confirm_resend=True), cookies=world["cookies"])
    assert r.status_code == 409 and len(world["sent"]) == 1
