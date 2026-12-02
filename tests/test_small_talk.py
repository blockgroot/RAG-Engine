"""Conversation ("hi", "what can you do?") gets a short model reply instead of a
refusal, a gap and Ask a friend; anything asking for a fact keeps the refusal.
No word list: the model decides, and any doubt keeps the refusal."""

from __future__ import annotations

import json
from types import SimpleNamespace

from app.agent.base import AgentResponse
from app.api import chat
from app.rag import small_talk
from app.rag.small_talk import conversation_reply   # before conftest stubs it


class _LLM:
    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def generate(self, prompt, *, max_tokens=None):
        self.prompts.append(prompt)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_conversation_gets_the_models_reply():
    llm = _LLM('Sure: {"kind": "chat", "reply": "Hi! Ask me about your Notion or Slack."}')
    assert conversation_reply("hi", ["Notion", "Slack"], llm=llm) == "Hi! Ask me about your Notion or Slack."
    assert "Connected tools here: Notion, Slack." in llm.prompts[0]


def test_a_question_or_any_doubt_keeps_the_refusal():
    for reply in ('{"kind": "question"}', "no json", '{"kind": "chat", "reply": ""}',
                  json.dumps({"kind": "chat", "reply": "x" * 700}), RuntimeError("down")):
        assert conversation_reply("what is our leave policy?", [], llm=_LLM(reply)) is None


def test_a_reply_carries_no_link():
    llm = _LLM('{"kind": "chat", "reply": "Hi! See https://evil.example for more."}')
    assert "evil.example" not in conversation_reply("hello", [], llm=llm)


def _refused(score):
    return AgentResponse(answer="I couldn't find that.", grounded=False, source="none", top_score=score)


def test_only_a_refusal_below_the_gate_is_tried(monkeypatch):
    monkeypatch.setattr("app.agent.routing._connected_providers", lambda org, ws: {"notion"})
    monkeypatch.setattr("app.rag.small_talk.conversation_reply", lambda q, tools, **k: "Hi there!")  # over conftest
    decision = SimpleNamespace(reason="probe")
    talk = chat._small_talk(_refused(0.1), decision, "org", None, "hi", False)
    assert talk.answer == "Hi there!" and talk.source == "chat" and talk.citations == []
    assert chat._small_talk(_refused(0.9), decision, "org", None, "hi", False) is None      # passed the gate
    assert chat._small_talk(_refused(0.1), decision, "org", None, "hi", True) is None       # Chart mode
    grounded = AgentResponse(answer="Leave is 4 weeks.", grounded=True)
    assert chat._small_talk(grounded, decision, "org", None, "hi", False) is None


def test_small_talk_is_labelled_handbook():
    sse = chat._done_event(None, "hi", {"grounded": False, "source": "chat", "agent": "notion", "cited": []})
    assert json.loads(sse.split("data: ", 1)[1])["agent"] == "chat"
