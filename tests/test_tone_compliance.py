"""Tone: the MODE meta-language guard and its one retry.

Deterministic fakes — no DB / real LLM.
"""

from __future__ import annotations

from app.config.settings import RagSettings, RecoverySettings, ReuseSettings
from app.rag.pipeline import RagPipeline, _parse_tagged_mode, _violates_mode_b_tone
from app.rag.prompts import build_grounded_prompt

from .fakes import KeywordEmbedder, RecordingLLM, TopicAwareVectorStore

ORG = "org-tone"
FALLBACK = "I don't have information on that in the available policy documents."


def _pipeline(
    llm: RecordingLLM,
    store: TopicAwareVectorStore,
) -> RagPipeline:
    return RagPipeline(
        llm=llm,
        embedder=KeywordEmbedder(),
        store=store,
        settings=RagSettings(top_k=3, similarity_threshold=0.35, fallback_response=FALLBACK),
        memory=None,
        web_search=None,
        retriever=None,
        reuse_settings=ReuseSettings(enabled=False),
        recovery_settings=RecoverySettings(enabled=False),
    )


VIOLATING_MODE_B = (
    "MODE: B\n\n"
    "The documents do not explicitly answer this question. I cannot give a "
    "definitive answer from the available documents."
)
COMPLIANT_MODE_B = (
    "MODE: B\n\n"
    "You have access to 25 days of paid annual leave [1]. For parental leave "
    "specifics, your HR team can help."
)
FACTUAL_COUNSELLING = (
    "MODE: A\n\n"
    "You have a few counselling options available:\n"
    "- Fill out the Counselling Support Google Form\n"
    "- HR will connect you with a counsellor"
)
FACTUAL_MENTAL_HEALTH = (
    "MODE: A\n\n"
    "Under the mental health policy you have access to:\n"
    "- Two paid mental-health days per calendar year\n"
    "- Professional counselling"
)


def test_parse_tagged_mode_extracts_mode_and_text():
    mode, text = _parse_tagged_mode("MODE: B\n\nHello there.")
    assert mode == "B"
    assert text == "Hello there."


def test_parse_tagged_mode_is_case_insensitive_and_tolerant_of_whitespace():
    mode, text = _parse_tagged_mode("  mode: a  \n\n\n  25 days. [1]")
    assert mode == "A"
    assert text == "25 days. [1]"


def test_parse_tagged_mode_returns_none_for_untagged_text():
    mode, text = _parse_tagged_mode("25 days. [1]")
    assert mode is None
    assert text == "25 days. [1]"


def test_violates_mode_b_tone_catches_source_narration_patterns():
    """Structural detector — not a phrase laundry list."""
    assert _violates_mode_b_tone("The document says employees get 25 days.")
    assert _violates_mode_b_tone("The doc mentions employees get 25 days.")
    assert _violates_mode_b_tone("The docs do not contain that information.")
    assert _violates_mode_b_tone("According to the doc, leave is 25 days.")
    assert _violates_mode_b_tone(
        "I cannot give a definitive answer from the available documents."
    )
    assert _violates_mode_b_tone("The documents do not explicitly answer this.")


def test_violates_mode_b_tone_false_for_natural_language():
    assert not _violates_mode_b_tone(
        "You have access to 25 days of paid annual leave [1]. "
        "For parental leave specifics, your HR team can help."
    )


def test_grounded_prompt_has_no_required_tone_block():
    prompt = build_grounded_prompt("q", ["chunk"], FALLBACK)
    assert "REQUIRED_TONE" not in prompt
    assert "I'm sorry you've been feeling" not in prompt


def test_generate_retries_once_when_mode_b_violates_tone():
    llm = RecordingLLM(answers=[VIOLATING_MODE_B, COMPLIANT_MODE_B])
    store = TopicAwareVectorStore(ORG, [("doc-1", "leave: 25 days annual")])
    pipeline = _pipeline(llm, store)

    result = pipeline.answer("What is the parental leave policy?", ORG)

    assert llm.grounded_calls == 2
    assert result.tone_retry_used is True
    assert result.response_mode == "B"


def test_generate_does_not_retry_when_mode_b_is_already_compliant():
    llm = RecordingLLM(answer=COMPLIANT_MODE_B)
    store = TopicAwareVectorStore(ORG, [("doc-1", "leave: 25 days annual")])
    pipeline = _pipeline(llm, store)

    result = pipeline.answer("What is the parental leave policy?", ORG)

    assert llm.grounded_calls == 1
    assert result.tone_retry_used is False


def test_generate_gracefully_degrades_if_retry_still_violates():
    llm = RecordingLLM(answers=[VIOLATING_MODE_B, VIOLATING_MODE_B])
    store = TopicAwareVectorStore(ORG, [("doc-1", "leave: 25 days annual")])
    pipeline = _pipeline(llm, store)

    result = pipeline.answer("What is the parental leave policy?", ORG)

    assert llm.grounded_calls == 2
    assert result.tone_retry_used is True
    assert result.answered is True


def test_generate_retries_mode_a_when_it_contains_forbidden_phrase():
    llm = RecordingLLM(
        answers=[
            "MODE: A\n\nThe document says employees get 25 days. [1]",
            "MODE: A\n\nYou get 25 days of paid annual leave. [1]",
        ]
    )
    store = TopicAwareVectorStore(ORG, [("doc-1", "leave: 25 days annual")])
    pipeline = _pipeline(llm, store)

    result = pipeline.answer("How many annual leave days do I get?", ORG)

    assert llm.grounded_calls == 2
    assert result.tone_retry_used is True
    assert "the document says" not in result.answer.lower()


def test_untagged_answer_degrades_gracefully_no_tone_check():
    llm = RecordingLLM(answer="25 days. [1]")
    store = TopicAwareVectorStore(ORG, [("doc-1", "leave: 25 days annual")])
    pipeline = _pipeline(llm, store)

    result = pipeline.answer("How many annual leave days do I get?", ORG)

    assert llm.grounded_calls == 1
    assert result.response_mode is None


def test_mode_c_tag_still_detected_as_fallback():
    llm = RecordingLLM(answer=f"MODE: C\n\n{FALLBACK}")
    store = TopicAwareVectorStore(ORG, [("doc-1", "leave: 25 days annual")])
    pipeline = _pipeline(llm, store)

    result = pipeline.answer("How many annual leave days do I get?", ORG)

    assert result.answered is False


def test_a_mode_tag_after_a_short_lead_in_is_still_the_tag():
    """Staging, Claude Haiku: "The CONTEXT lists ... \\n\\nMODE: B\\n\\n..." shipped the
    tag mid-answer and skipped the audit."""
    from app.rag.pipeline import _parse_tagged_mode

    raw = ("The CONTEXT lists the owner but not who closed it.\n\nMODE: B\n\n"
           "L-1076 is owned by Kavya Nair [1].")
    assert _parse_tagged_mode(raw) == ("B", "L-1076 is owned by Kavya Nair [1].")


def test_a_mode_word_deep_inside_a_long_answer_is_not_a_tag():
    from app.rag.pipeline import _parse_tagged_mode

    raw = "x" * 600 + "\nMODE: A\nmore"
    assert _parse_tagged_mode(raw) == (None, raw)
