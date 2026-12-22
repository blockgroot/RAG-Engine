"""In a space, Ask's question check also answers "about the whole collection?",
so the pipeline does not ask it again. A verdict is reused only for the exact
text it was given for; anything else is asked as before."""

from __future__ import annotations

from app.agent import routing
from app.insights import resolve
from app.rag import scope_intent
from app.rag.check_memo import close_check_memo, open_check_memo
from app.rag.scope_intent import OVERVIEW, SPECIFIC, note_scope_verdict, scope_intent_for


class _Llm:
    def __init__(self, reply: str):
        self.reply = reply
        self.prompts: list[str] = []

    def generate(self, prompt, **kw):
        self.prompts.append(prompt)
        return self.reply


# -- the question check ------------------------------------------------------


def test_the_check_is_unchanged_outside_a_space():
    prompt = resolve._route_prompt("what is the leave policy?", github=False)
    assert "overview" not in prompt


def test_the_check_asks_overview_only_when_told():
    prompt = resolve._route_prompt("catch me up", github=False, overview=True)
    assert scope_intent.OVERVIEW_RULE in prompt
    assert '"overview": true|false' in prompt


def test_the_check_reads_the_overview_field():
    reply = '{"chart": null, "overview": true, "live": false}'
    assert resolve.classify_route("q", github=False, llm=_Llm(reply), overview=True).overview is True
    reply = '{"chart": null, "overview": false, "live": false}'
    assert resolve.classify_route("q", github=False, llm=_Llm(reply), overview=True).overview is False
    # Missing or not a bool: no verdict, the pipeline asks its own check.
    reply = '{"chart": null, "overview": "yes", "live": false}'
    assert resolve.classify_route("q", github=False, llm=_Llm(reply), overview=True).overview is None
    # Not asked: never read, even if the model wrote it.
    reply = '{"chart": null, "overview": true, "live": false}'
    assert resolve.classify_route("q", github=False, llm=_Llm(reply)).overview is None


# -- reuse -------------------------------------------------------------------


def test_a_noted_verdict_saves_the_call_for_the_same_text():
    token = open_check_memo()
    try:
        note_scope_verdict("Catch me up  on this space?", True)
        llm = _Llm("specific")
        # Spacing and case differ (query normalisation); the text does not.
        assert scope_intent_for("catch me up on this space?", llm=llm) == OVERVIEW
        assert llm.prompts == []
    finally:
        close_check_memo(token)


def test_other_text_is_still_asked_and_then_remembered():
    token = open_check_memo()
    try:
        note_scope_verdict("summarise it", True)
        llm = _Llm("specific")
        # A rewritten follow-up is other text: asked, as before.
        assert scope_intent_for("Summarise the leave policy?", llm=llm) == SPECIFIC
        assert scope_intent_for("Summarise the leave policy?", llm=llm) == SPECIFIC
        assert len(llm.prompts) == 1
    finally:
        close_check_memo(token)


def test_without_an_open_request_every_call_asks():
    llm = _Llm("overview")
    note_scope_verdict("q", False)  # nowhere to note it
    assert scope_intent_for("q", llm=llm) == OVERVIEW
    assert scope_intent_for("q", llm=llm) == OVERVIEW
    assert len(llm.prompts) == 2


# -- routing -----------------------------------------------------------------


def _route(monkeypatch, *, workspace_id, opened, reply_overview=True, checked=None):
    seen = {}

    def _check(question, **kw):
        seen.update(kw)
        return resolve.AskIntent("qa", overview=reply_overview if kw.get("overview") else None)

    monkeypatch.setattr(resolve, "classify_route", _check)
    token = open_check_memo() if opened else None
    try:
        routing._try_question_route("catch me up", {"notion"}, "org", workspace_id)
        llm = _Llm("specific")
        intent = scope_intent_for(checked or "catch me up", llm=llm)
        return seen, intent, llm
    finally:
        if token is not None:
            close_check_memo(token)


def test_routing_in_a_space_asks_and_the_pipeline_reuses_it(monkeypatch):
    seen, intent, llm = _route(monkeypatch, workspace_id="ws-1", opened=True)
    assert seen["overview"] is True
    assert intent == OVERVIEW and llm.prompts == []


def test_routing_company_wide_does_not_ask(monkeypatch):
    seen, _, llm = _route(monkeypatch, workspace_id=None, opened=True)
    assert seen["overview"] is False
    assert len(llm.prompts) == 1


def test_routing_without_an_open_request_does_not_ask(monkeypatch):
    seen, _, _ = _route(monkeypatch, workspace_id="ws-1", opened=False)
    assert seen["overview"] is False


def test_no_verdict_from_the_check_means_the_pipeline_asks(monkeypatch):
    _, intent, llm = _route(monkeypatch, workspace_id="ws-1", opened=True, reply_overview=None)
    assert intent == SPECIFIC and len(llm.prompts) == 1
