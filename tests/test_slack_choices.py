"""Slack "Which one?" buttons: drawn from the reply's options, a click re-asks
as the clicker in the same place, once."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

from fastapi.testclient import TestClient

from app.api import slack_act, slack_events

CHOICES = [{"label": "Sick leave", "ask": "how many leaves: Sick leave"},
           {"label": "Casual leave", "ask": "how many leaves: Casual leave"}]


def test_options_become_buttons_and_leave_the_text():
    text = "Which leave do you mean?\n\n- Sick leave\n- Casual leave"
    shown = slack_events._without_choice_lines(text, CHOICES)
    assert shown == "Which leave do you mean?"
    blocks = slack_events._choice_blocks(shown, CHOICES)
    assert blocks[0]["text"]["text"] == shown
    buttons = blocks[1]["elements"]
    assert [b["text"]["text"] for b in buttons] == ["Sick leave", "Casual leave"]
    assert [b["value"] for b in buttons] == [c["ask"] for c in CHOICES]
    assert len({b["action_id"] for b in buttons}) == 2  # unique in the block
    assert all(b["action_id"].startswith(slack_events.CHOOSE) for b in buttons)


def test_no_options_or_too_long_is_plain_text():
    assert slack_events._choice_blocks("x", []) is None
    assert slack_events._choice_blocks("x" * 3001, CHOICES) is None
    assert slack_events._choice_blocks("x", [{"label": "a", "ask": "q" * 2001}]) is None


def _click(monkeypatch, *, channel, thread_ts=None, first=True):
    said, asked = [], []
    monkeypatch.setattr(slack_act, "_respond_raw", lambda url, body: said.append(body))
    monkeypatch.setattr(slack_events, "_first_delivery", lambda eid, team, event: first)
    monkeypatch.setattr(slack_events, "_answer_durably",
                        lambda eid, event, team, waited: asked.append((eid, event, team)))
    message = {"ts": "200.1", "text": "Which leave?",
               "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": "Which leave?"}},
                          {"type": "actions", "elements": []}]}
    if thread_ts:
        message["thread_ts"] = thread_ts
    payload = {"type": "block_actions", "team": {"id": "T1"}, "user": {"id": "U9"},
               "channel": {"id": channel}, "response_url": "https://hooks.slack.com/x",
               "message": message}
    action = {"action_id": "hb_choose_0", "value": CHOICES[0]["ask"],
              "text": {"type": "plain_text", "text": "Sick <leave>"}, "action_ts": "300.5"}
    slack_events.choose(payload, action)
    return said, asked


def test_a_click_in_a_dm_asks_inline_as_the_clicker(monkeypatch):
    said, asked = _click(monkeypatch, channel="D123")
    eid, event, team = asked[0]
    assert team == "T1" and eid == "choose:300.5"
    assert event["user"] == "U9" and event["text"] == CHOICES[0]["ask"]
    assert event["channel_type"] == "im" and event["thread_ts"] is None
    # The buttons are replaced by who picked what; the question stays.
    blocks = said[0]["blocks"]
    assert said[0]["replace_original"] and [b["type"] for b in blocks] == ["section", "context"]
    assert blocks[-1]["elements"][0]["text"] == "<@U9> picked *Sick &lt;leave&gt;*"


def test_a_click_in_a_channel_answers_in_that_thread(monkeypatch):
    _said, asked = _click(monkeypatch, channel="C123", thread_ts="100.0")
    event = asked[0][1]
    assert event["channel_type"] == "channel" and event["thread_ts"] == "100.0"


def test_a_click_already_taken_is_not_answered_twice(monkeypatch):
    _said, asked = _click(monkeypatch, channel="D123", first=False)
    assert asked == []


def test_the_click_route_sends_choices_to_choose(monkeypatch):
    from app.api.main import create_app

    monkeypatch.setenv("SLACK_SIGNING_SECRET", "shh")
    chosen = []
    monkeypatch.setattr(slack_events, "choose", lambda payload, act: chosen.append(act["value"]))
    body = urlencode({"payload": json.dumps({
        "type": "block_actions", "actions": [{"action_id": "hb_choose_1", "value": "q: B"}]})})
    ts = str(int(time.time()))
    sig = "v0=" + hmac.new(b"shh", f"v0:{ts}:{body}".encode(), hashlib.sha256).hexdigest()
    ok = TestClient(create_app()).post("/slack/interactivity", content=body, headers={
        "X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig,
        "Content-Type": "application/x-www-form-urlencoded"})
    assert ok.status_code == 200 and chosen == ["q: B"]
