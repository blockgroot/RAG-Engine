"""A colleague's reply to an Ask a friend note is noticed the moment Slack reports
it, and nothing else is: Slack sends every DM of a signed-in asker, so only a
message FROM the colleague, IN the note's DM, AFTER the note is kept (when and a
link, never text), and a DM between people is never answered as a question."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from app.api import slack_events
from app.askfriend import replies, slack_link
from app.memory.conversations import AskFriendWatch, ask_friend_watches, set_ask_friend_status
from .ask_friend_support import add_turn, make_conversation, make_org, make_user, turn_meta
from .conftest import requires_db

SECRET = "test-slack-signing-secret"


def _watch(**record) -> AskFriendWatch:
    return AskFriendWatch("c1", "u1", 0, {"dm": "T1:D9", "to_slack": "U_B", "after": "100.0", **record})


def _msg(**over) -> dict:
    return {"type": "message", "channel_type": "im", "channel": "D9", "user": "U_B", "ts": "101.5", **over}


# -- which message is the reply ---------------------------------------------------

def test_dm_messages_are_recognised():
    assert replies.is_dm_message(_msg())
    assert replies.is_dm_message({"type": "message", "channel": "D9"})  # an edit, no channel_type
    assert not replies.is_dm_message({"type": "message", "channel_type": "channel", "channel": "C1"})
    assert not replies.is_dm_message({"type": "app_mention", "channel": "D9"})


@pytest.mark.parametrize("event, expected", [
    (_msg(), True),
    (_msg(thread_ts="100.0"), True),                 # a thread reply under the note
    (_msg(subtype="file_share"), True),
    (_msg(user="U_ME"), False),                      # the asker's own note or follow-up
    (_msg(ts="99.0"), False),                        # before the note went out
    (_msg(subtype="message_changed"), False),        # an edit of an old message
    (_msg(bot_id="B1"), False),
])
def test_only_the_colleagues_later_message_counts(event, expected):
    assert replies._is_reply(event, _watch()) is expected


def test_a_note_with_no_colleague_id_never_matches():
    assert replies._is_reply(_msg(), _watch(to_slack=None)) is False


# -- recorded once, with a link, never the text -------------------------------------

@pytest.fixture
def note(org_cleanup):
    org = make_org()
    org_cleanup.append(org)
    asker = make_user(org, name="Sana")
    colleague = make_user(org, name="Priya")
    cid = make_conversation(org, asker)
    add_turn(cid, org, "Who owns billing?", "I couldn't find that.", meta={"source": "x", "ask_friend": True})
    from app.memory.conversations import claim_ask_friend
    assert claim_ask_friend(conversation_id=cid, org_id=org, user_id=asker, turn_index=0,
                            entry={"to_name": "Priya", "to_user_id": colleague, "via": "slack",
                                   "status": "sending", "at": "2026-11-20T10:00:00+00:00"})
    set_ask_friend_status(conversation_id=cid, org_id=org, user_id=asker, turn_index=0, status="sent",
                          dm=f"T1:D{uuid.uuid4().hex[:8]}", to_slack="U_B", after="100.0")
    return {"org": org, "asker": asker, "cid": cid, "dm": turn_meta(cid)["ask_friend_sent"]["dm"]}


@pytest.fixture
def _recent(monkeypatch):
    """The fixture's note is dated 20 Nov 2026; keep it inside the watch window."""
    monkeypatch.setattr("app.memory.conversations.REPLY_WATCH_DAYS", 36500)


@requires_db
def test_watches_find_the_note_only_in_its_own_company(note, _recent, org_cleanup):
    assert [w.conversation_id for w in ask_friend_watches(note["org"], note["dm"])] == [note["cid"]]
    other = make_org()
    org_cleanup.append(other)
    assert ask_friend_watches(other, note["dm"]) == []               # another company, same team id
    assert ask_friend_watches(note["org"], "T1:DOTHER") == []


@requires_db
def test_an_old_note_is_no_longer_watched(note):
    """Sent 20 Nov 2026, outside the real REPLY_WATCH_DAYS (7)."""
    assert ask_friend_watches(note["org"], note["dm"]) == []


@requires_db
def test_reply_is_recorded_once_with_a_link_and_no_text(note, _recent, monkeypatch):
    monkeypatch.setattr(slack_link, "user_token", lambda org, user: ("xoxp", "T1", "U_ME"))
    links = []
    monkeypatch.setattr(replies, "permalink",
                        lambda tok, ch, ts: links.append((tok, ch, ts)) or "https://x.slack.com/archives/D9/p1015")
    offered = []
    monkeypatch.setattr("app.askfriend.answers.offer_from_reply", lambda *a: offered.append(a))
    watches = ask_friend_watches(note["org"], note["dm"])
    event = _msg(channel=note["dm"].split(":")[1], text="It's the finance team, ask Ravi.")
    assert replies.record_replies(note["org"], event, watches) == 1
    assert offered == [(note["org"], note["cid"], note["asker"], 0, "xoxp")]   # the colleague is asked at once
    record = turn_meta(note["cid"])["ask_friend_sent"]
    assert record["reply_link"] == "https://x.slack.com/archives/D9/p1015" and record["replied_at"]
    assert "Ravi" not in json.dumps(record)                        # what they wrote is never kept
    assert links[0][0] == "xoxp"                                     # looked up with the asker's token
    # Still watched until a share offer exists (a later message may be the answer),
    # and a resend is never recorded twice.
    assert ask_friend_watches(note["org"], note["dm"])
    assert replies.record_replies(note["org"], event, watches) == 0


@requires_db
def test_the_askers_own_message_is_not_a_reply(note, _recent, monkeypatch):
    monkeypatch.setattr(slack_link, "user_token", lambda org, user: None)
    watches = ask_friend_watches(note["org"], note["dm"])
    assert replies.record_replies(note["org"], _msg(user="U_ME"), watches) == 0
    assert "replied_at" not in turn_meta(note["cid"])["ask_friend_sent"]


# -- the events route: a DM between people is never a question --------------------------

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SLACK_SIGNING_SECRET", SECRET)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-jwt-secret-do-not-use-in-prod")
    from app.api.main import create_app

    return TestClient(create_app())


def _post(client, event: dict, *, bot: bool) -> None:
    body = {"type": "event_callback", "team_id": "T1", "event_id": f"Ev{uuid.uuid4().hex[:6]}",
            "authorizations": [{"team_id": "T1", "user_id": "UBOT" if bot else "U_ME", "is_bot": bot}],
            "event": event}
    raw = json.dumps(body).encode()
    ts = str(int(time.time()))
    sig = "v0=" + hmac.new(SECRET.encode(), b"v0:" + ts.encode() + b":" + raw, hashlib.sha256).hexdigest()
    assert client.post("/slack/events", content=raw,
                       headers={"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig}).status_code == 200


@pytest.fixture
def route(monkeypatch):
    """The answering path and the reply path, recorded instead of run."""
    calls = {"answered": [], "recorded": [], "receipts": []}
    monkeypatch.setattr(slack_events, "_org_for_team", lambda team: ("org-1", None))
    monkeypatch.setattr(slack_events, "_first_delivery",
                        lambda event_id, *a: calls["receipts"].append(event_id) or True)
    monkeypatch.setattr(slack_events, "_answer_durably", lambda *a, **k: calls["answered"].append(a))
    monkeypatch.setattr(slack_events.askfriend_replies, "watching", lambda org, team, event: [])
    monkeypatch.setattr(slack_events.askfriend_replies, "record_replies",
                        lambda org, event, watches: calls["recorded"].append(event))
    return calls


def test_a_dm_between_people_is_dropped_unread(client, route, monkeypatch):
    monkeypatch.setattr(slack_events, "_is_bot_dm", lambda team, event: False)
    _post(client, _msg(text="private chat"), bot=False)
    assert route["answered"] == [] and route["receipts"] == []      # not answered, not even stored


def test_a_question_to_the_bot_is_still_answered(client, route, monkeypatch):
    monkeypatch.setattr(slack_events, "_is_bot_dm",
                        lambda team, event: (_ for _ in ()).throw(AssertionError("not needed")))
    _post(client, _msg(channel="DBOT", user="U1", text="what is our leave policy?"), bot=True)
    assert len(route["answered"]) == 1


def test_a_bot_dm_delivered_under_a_persons_sign_in_is_still_answered(client, route, monkeypatch):
    """Slack may name the person's installation for their DM with the bot."""
    monkeypatch.setattr(slack_events, "_is_bot_dm", lambda team, event: True)
    _post(client, _msg(channel="DBOT", user="U1", text="q"), bot=False)
    assert len(route["answered"]) == 1


def test_a_reply_in_a_watched_dm_is_recorded_not_answered(client, route, monkeypatch):
    monkeypatch.setattr(slack_events.askfriend_replies, "watching", lambda org, team, event: [_watch()])
    _post(client, _msg(text="the answer"), bot=False)
    assert len(route["recorded"]) == 1 and route["answered"] == [] and route["receipts"] == []


def test_bot_dm_lookup_keeps_only_successes(monkeypatch):
    slack_events._BOT_DMS.clear()
    monkeypatch.setattr(slack_events, "_org_for_team", lambda team: ("org-1", None))
    monkeypatch.setattr(slack_events, "get_live_connection_token", lambda *a, **k: "xoxb")
    answers = iter([None, "DBOT"])
    monkeypatch.setattr(slack_events, "open_dm", lambda tok, user: next(answers))
    event = {"user": "U1", "channel": "DBOT"}
    assert slack_events._is_bot_dm("T1", event) is False   # Slack failed: unknown is not ours
    assert slack_events._is_bot_dm("T1", event) is True    # tried again, not silenced for good
    assert slack_events._is_bot_dm("T1", {"user": "U1", "channel": "DPEOPLE"}) is False
