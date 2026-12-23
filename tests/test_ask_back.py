"""Mode Q: the answer asks back "which one?" with options quoted from CONTEXT.

Off (``RAG_ASK_WHICH`` unset) the prompt is byte-identical and a "MODE: Q"
reply is not special. On, a reply is kept only when every option is in the
block it names; otherwise it is the refusal. A kept one skips the audit.
"""

from __future__ import annotations

from app.agent.base import AgentResponse
from app.api.chat_stream import _choices
from app.config.settings import AuditSettings, RagSettings, RecoverySettings, ReuseSettings
from app.rag import clarify
from app.rag.pipeline import RagPipeline
from app.rag.prompts import build_grounded_prompt
from .fakes import KeywordEmbedder, RecordingLLM, RecordingVectorStore

ORG = "org-ask-back"
FALLBACK = "I don't have information on that in the available policy documents."
LEAVE = "Sick leave: 12 days a year. Casual leave: 8 days a year. Maternity leave: 26 weeks."
ASK = "MODE: Q\n\nWhich leave do you mean?\n- Sick leave [1]\n- Casual leave [1]\n- Maternity leave [1]"


def _pipeline(llm, *, ask_which: bool) -> RagPipeline:
    return RagPipeline(
        llm=llm, embedder=KeywordEmbedder(),
        store=RecordingVectorStore(ORG, content=LEAVE),
        settings=RagSettings(top_k=3, similarity_threshold=0.1, fallback_response=FALLBACK,
                             ask_which=ask_which),
        memory=None, web_search=None, retriever=None,
        reuse_settings=ReuseSettings(enabled=False),
        recovery_settings=RecoverySettings(enabled=False),
        audit_settings=AuditSettings(enabled=True),
    )


def test_prompt_unchanged_when_off():
    args = dict(question="how many leaves?", contexts=[LEAVE], fallback_response=FALLBACK)
    off = build_grounded_prompt(**args)
    assert off == build_grounded_prompt(**args, ask_which_rule=False)
    assert "MODE: Q" not in off
    assert "MODE: Q" in build_grounded_prompt(**args, ask_which_rule=True)


def test_parse_keeps_options_quoted_from_their_block():
    asked = clarify.parse(ASK, [LEAVE])
    assert asked == clarify.AskBack("Which leave do you mean?",
                                    ("Sick leave", "Casual leave", "Maternity leave"))
    assert asked.text() == "Which leave do you mean?\n\n- Sick leave\n- Casual leave\n- Maternity leave"


def test_parse_refuses_anything_it_cannot_verify():
    def ask(*options):
        return "MODE: Q\n\nWhich one?\n" + "\n".join(options)
    assert clarify.parse(ask("- Sick leave [1]", "- Paternity leave [1]"), [LEAVE]) is None  # not in block
    assert clarify.parse(ask("- Sick leave [1]", "- Casual leave [2]"), [LEAVE]) is None    # no block 2
    assert clarify.parse(ask("- Sick leave [1]"), [LEAVE]) is None                         # one option
    assert clarify.parse(ask("- Sick leave [1]", "- Sick leave [1]"), [LEAVE]) is None      # one distinct
    assert clarify.parse(ask("- Sick leave [1]", "Casual leave"), [LEAVE]) is None          # not an option
    assert clarify.parse(ask("- Sick leave [1]", "- see http://x.io [1]"),
                         [LEAVE + " see http://x.io"]) is None                              # a link
    assert clarify.parse("MODE: A\n\nSick leave is 12 days.", [LEAVE]) is None


def test_off_a_mode_q_reply_is_not_special():
    llm = RecordingLLM(answer=ASK)
    result = _pipeline(llm, ask_which=False).answer("how many leaves do I get?", org_id=ORG)
    assert result.choices == ()
    assert result.response_mode is None
    assert llm.audit_calls == 1   # audited like any untagged reply, as before


def test_on_a_verified_ask_back_is_kept_and_not_audited():
    llm = RecordingLLM(answer=ASK)
    result = _pipeline(llm, ask_which=True).answer("how many leaves do I get?", org_id=ORG)
    assert result.answered is True
    assert result.response_mode == "Q"
    assert result.choices == ("Sick leave", "Casual leave", "Maternity leave")
    assert result.answer.startswith("Which leave do you mean?")
    assert llm.audit_calls == 0


def test_on_an_unverified_ask_back_is_the_refusal():
    llm = RecordingLLM(answer="MODE: Q\n\nWhich?\n- Paternity leave [1]\n- Sick leave [1]")
    result = _pipeline(llm, ask_which=True).answer("how many leaves do I get?", org_id=ORG)
    assert result.answered is False
    assert result.answer == FALLBACK
    assert result.choices == ()


def test_choice_reasks_the_question_with_the_option():
    result = AgentResponse(answer="x", grounded=True, choices=("Sick leave",))
    assert _choices("how many leaves do I get?", result) == [
        {"label": "Sick leave", "ask": "how many leaves do I get: Sick leave"}]


def test_slack_thread_reply_never_asks_back_even_when_on():
    llm = RecordingLLM(answer=ASK)
    result = _pipeline(llm, ask_which=True).answer_from_conversation(
        "how many leaves do I get?", "#general", LEAVE, org_id=ORG)
    assert all("MODE: Q" not in p for p in llm.prompts)   # the prompt as before
    assert result.choices == ()
    assert result.response_mode is None


def test_on_the_ask_back_rule_reaches_the_normal_answer_prompt():
    llm = RecordingLLM(answer=ASK)
    _pipeline(llm, ask_which=True).answer("how many leaves do I get?", org_id=ORG)
    assert any("MODE: Q" in p for p in llm.prompts)


def test_a_tag_after_a_short_lead_in_is_an_ask_back():
    # Haiku on staging: a sentence of narration, then the tag (the lead-in is dropped).
    raw = "Several leave types differ, so I'll ask.\n\n" + ASK
    assert clarify.is_tagged(raw)
    assert clarify.parse(raw, [LEAVE]).question == "Which leave do you mean?"


def test_seven_kinds_are_kept_whole():
    kinds = [f"Kind {c} leave" for c in "ABCDEFG"]
    raw = "MODE: Q\n\nWhich one?\n" + "\n".join(f"- {k} [1]" for k in kinds)
    assert clarify.parse(raw, [". ".join(kinds)]).options == tuple(kinds)


def test_a_reopened_chat_keeps_its_options():
    """The options are saved on the turn, so a reopened chat shows the picker again."""
    from app.memory import conversations as store
    choices = [{"label": "Sick leave", "ask": "how many leaves: Sick leave"},
               {"label": "Casual leave", "ask": "how many leaves: Casual leave"}]
    meta = store.meta_for_storage({"source": "notion", "choices": choices, "citations": []})
    assert store.meta_for_history(meta)["choices"] == choices
    assert "choices" not in store.meta_for_storage({"source": "notion", "choices": [], "citations": []})
