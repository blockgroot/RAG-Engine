"""Ask's question check also writes the follow-up rewrite, the split into
sub-questions and the asker's new facts, so those three background calls are
not made. Each is asked only when the request would use it, kept only for
exactly the text it was written for, and anything missing is asked as before."""

from __future__ import annotations

from app.agent import routing
from app.api import chat_stream
from app.config.settings import (
    DecomposeSettings,
    MemorySettings,
    RagSettings,
    RecoverySettings,
    ReuseSettings,
)
from app.insights import resolve
from app.memory import personal
from app.memory.base import ConversationContext, Turn
from app.rag import check_memo, prompts
from app.rag.pipeline import RagPipeline
from app.rag.request_budget import RequestBudget
from app.config.settings import RequestBudgetSettings

from .fakes import InMemoryConversationStore, KeywordEmbedder, RecordingLLM, RecordingVectorStore

FOLLOW = check_memo.FollowUp(None, [("How do I request WFH?", "Ask your manager.")], ())


class _Llm:
    def __init__(self, reply: str):
        self.reply, self.prompts = reply, []

    def generate(self, prompt, **kw):
        self.prompts.append(prompt)
        return self.reply


# -- the prompt ---------------------------------------------------------------


def test_the_check_is_unchanged_when_nothing_extra_is_asked():
    plain = resolve._route_prompt("who approves it?", github=False)
    for field in ('"standalone"', '"parts"', '"facts"', "CONVERSATION:", "KNOWN FACTS"):
        assert field not in plain


def test_the_check_uses_the_rewrite_and_fact_rules_word_for_word():
    prompt = resolve._route_prompt("who approves it?", github=False, follow_up=FOLLOW,
                                   parts=True, facts_known=("Works in Pune",))
    assert prompts.rewrite_rules(False) in prompt
    assert personal.FACT_RULES in prompt
    assert '"standalone": "...?"' in prompt and '"parts": ["...?"]' in prompt
    assert "- Works in Pune" in prompt
    # The earlier answer is fenced after the policy, before the reminder.
    fence = prompt.index("<<<UNTRUSTED_CONVERSATION_CONTENT>>>")
    assert prompt.index("UNTRUSTED DATA") < fence < prompt.rindex("<<<END_UNTRUSTED_QUESTION>>>")


# -- reading the reply --------------------------------------------------------


def _intent(reply, **kw):
    return resolve.classify_route("who approves it?", github=False, llm=_Llm(reply), **kw)


def test_the_reply_fields_are_read_only_when_asked():
    reply = ('{"chart": null, "standalone": "Who approves work from home requests?", '
             '"parts": [], "facts": ["context: Works in Pune"], "live": false}')
    got = _intent(reply, follow_up=FOLLOW, parts=True, facts_known=())
    assert got.standalone == "Who approves work from home requests?"
    assert got.parts == () and got.facts == "context: Works in Pune"
    plain = _intent(reply)
    assert plain.standalone is None and plain.parts is None and plain.facts is None


def test_a_standalone_that_is_not_a_question_is_not_kept():
    got = _intent('{"chart": null, "standalone": "Approvals", "live": false}', follow_up=FOLLOW)
    assert got.standalone is None
    got = _intent('{"chart": null, "standalone": "' + "x" * 301 + '?", "live": false}', follow_up=FOLLOW)
    assert got.standalone is None


def test_malformed_parts_and_facts_are_not_kept():
    got = _intent('{"chart": null, "parts": "a?", "facts": [1], "live": false}',
                  parts=True, facts_known=())
    assert got.parts is None and got.facts is None


# -- routing notes them for the pipeline ---------------------------------------


def _route(monkeypatch, question, intent, *, follow_up=None, facts_known=None):
    seen = {}

    def _check(q, **kw):
        seen.update(kw)
        return intent

    monkeypatch.setattr(resolve, "classify_route", _check)
    monkeypatch.setattr(DecomposeSettings, "from_env", classmethod(lambda c: DecomposeSettings(True)))
    token = check_memo.open_check_memo()
    try:
        check_memo.note(check_memo.CONVERSATION, question, follow_up)
        check_memo.note(check_memo.FACTS_WANTED, question, facts_known)
        routing._try_question_route(question, {"notion"}, "org", None)
        return seen, {k: check_memo.recall(k, t) for k, t in (
            (check_memo.STANDALONE, question), (check_memo.FACTS, question),
            (check_memo.PARTS, question),
            (check_memo.PARTS, intent.standalone or ""))}
    finally:
        check_memo.close_check_memo(token)


def test_a_follow_up_is_rewritten_and_split_in_the_check(monkeypatch):
    intent = resolve.AskIntent("qa", standalone="Who approves WFH and who pays for it?",
                               parts=("Who approves WFH?", "Who pays for WFH?"))
    seen, memo = _route(monkeypatch, "and who approves it? who pays?", intent, follow_up=FOLLOW)
    assert seen["follow_up"] == FOLLOW and seen["parts"] is True and seen["facts_known"] is None
    assert memo[check_memo.STANDALONE] == intent.standalone
    # The split is kept for the rewritten text, the one the pipeline splits.
    assert check_memo.PARTS in memo and memo[check_memo.PARTS] == intent.parts


def test_a_follow_up_that_does_not_look_compound_is_not_split(monkeypatch):
    intent = resolve.AskIntent("qa", standalone="Who approves work from home requests?")
    seen, memo = _route(monkeypatch, "who approves it?", intent, follow_up=FOLLOW)
    assert seen["follow_up"] == FOLLOW and seen["parts"] is False
    assert memo[check_memo.STANDALONE] == intent.standalone


def test_a_first_question_asks_nothing_extra(monkeypatch):
    seen, memo = _route(monkeypatch, "what is the leave policy?", resolve.AskIntent("qa"))
    assert seen["follow_up"] is None and seen["parts"] is False and seen["facts_known"] is None
    assert all(v is None for v in memo.values())


def test_a_compound_first_question_is_split_in_the_check(monkeypatch):
    intent = resolve.AskIntent("qa", parts=("What is the leave policy?", "Who approves WFH?"))
    seen, _ = _route(monkeypatch, "What is the leave policy? Who approves WFH?", intent)
    assert seen["parts"] is True


def test_facts_are_asked_when_the_edge_wants_them(monkeypatch):
    intent = resolve.AskIntent("qa", facts="context: Works in Pune")
    seen, memo = _route(monkeypatch, "I work in Pune, what are the hours?", intent, facts_known=())
    assert seen["facts_known"] == ()
    assert memo[check_memo.FACTS] == "context: Works in Pune"


# -- the pipeline reuses them -------------------------------------------------


def _pipe(llm):
    return RagPipeline(
        llm=llm, embedder=KeywordEmbedder(), store=RecordingVectorStore("o"),
        settings=RagSettings(top_k=5, similarity_threshold=0.35, fallback_response="idk"),
        memory=InMemoryConversationStore(), web_search=None,
        memory_settings=MemorySettings(recent_turns=3), retriever=None,
        reuse_settings=ReuseSettings(enabled=False), recovery_settings=RecoverySettings(enabled=False),
    )


CONTEXT = ConversationContext(summary=None, recent_turns=[
    Turn(turn_index=0, question="What is the health allowance?",
         answer="The health allowance is Rs. 15,000 per year.")])


def _with_memo(notes, fn):
    token = check_memo.open_check_memo()
    try:
        for kind, text, value in notes:
            check_memo.note(kind, text, value)
        return fn()
    finally:
        check_memo.close_check_memo(token)


def test_the_rewrite_from_the_check_saves_the_call():
    llm = RecordingLLM()
    got = _with_memo([(check_memo.STANDALONE, "how much is it?", "How much is the health allowance?")],
                     lambda: _pipe(llm)._rewrite_question("how much is it?", CONTEXT))
    assert got == "How much is the health allowance?" and llm.prompts == []


def test_the_figure_guard_still_holds_for_the_checks_rewrite():
    llm = RecordingLLM()
    got = _with_memo([(check_memo.STANDALONE, "what can I spend it on?",
                       "What can I spend the Rs. 15,000 allowance on?")],
                     lambda: _pipe(llm)._rewrite_question("what can I spend it on?", CONTEXT))
    assert got == "what can I spend it on?" and llm.prompts == []


def test_without_the_checks_rewrite_the_pipeline_asks_as_before():
    llm = RecordingLLM()
    _with_memo([], lambda: _pipe(llm)._rewrite_question("how much is it?", CONTEXT))
    assert len(llm.prompts) == 1


def _decompose(notes, question, llm):
    budget = RequestBudget.from_settings(RequestBudgetSettings())
    return _with_memo(notes, lambda: _pipe(llm)._maybe_decompose(
        question, org_id="o", conversation_id=None, budget=budget))


Q2 = "What is the leave policy? Who approves WFH?"


def test_the_split_from_the_check_saves_the_call():
    llm = RecordingLLM()
    got = _decompose([(check_memo.PARTS, Q2, ("What is the leave policy?", "Who approves WFH?"))], Q2, llm)
    assert got == (["What is the leave policy?", "Who approves WFH?"], True) and llm.prompts == []
    one = _decompose([(check_memo.PARTS, Q2, ())], Q2, llm)
    assert one == ([Q2], False) and llm.prompts == []


def test_without_the_checks_split_the_pipeline_asks_as_before():
    llm = RecordingLLM()
    _decompose([], Q2, llm)
    assert len(llm.prompts) == 1


# -- personal facts -----------------------------------------------------------


def test_checked_facts_go_through_the_same_checks(monkeypatch):
    saved = []
    monkeypatch.setattr(personal, "save_facts", lambda o, u, c, facts: saved.extend(facts) or facts)
    got = personal.remember_checked("context: Works in Pune\ncontext: salary is 10 lakh\nnonsense",
                                    org_id="o", user_id="u", conversation_id="c", known=())
    assert ("context", "Works in Pune") in saved
    assert all("salary" not in t for _, t in saved) and len(got) == len(saved)


class _Pool:
    def __init__(self):
        self.calls = []

    def submit(self, fn, *a, **kw):
        self.calls.append(fn)
        return object()


def _turn(question):
    turn = chat_stream._MemoryTurn("o", "u", pending=[])
    turn.read = (question, "c", ())
    return turn


def test_the_edge_saves_the_checks_facts_without_a_call(monkeypatch):
    pool = _Pool()
    monkeypatch.setattr(chat_stream, "_MEMORY_POOL", pool)
    q = "I work in Pune, what are the hours?"
    _with_memo([(check_memo.FACTS, q, "context: Works in Pune")],
               lambda: chat_stream._read_facts(_turn(q)))
    assert pool.calls == [personal.remember_checked]


def test_the_edge_reads_the_question_itself_when_the_check_did_not(monkeypatch):
    pool = _Pool()
    monkeypatch.setattr(chat_stream, "_MEMORY_POOL", pool)
    turn = _turn("I work in Pune, what are the hours?")
    _with_memo([], lambda: chat_stream._read_facts(turn))
    assert pool.calls == [personal.remember_from_question]
    chat_stream._read_facts(turn)  # started once, never twice
    assert len(pool.calls) == 1
