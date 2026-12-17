"""Does answering this question need the WHOLE corpus, or the best few chunks?

Ranked retrieval answers "summarise everything here" from a handful of
chunks, a partial answer that looks complete. The trigger is the
question's intent: a word list misfires ("summarise what Sana said about
X" is specific), and reading whole whenever it fits is not intent.

One small classifier with a CLOSED output set, validated, failing open to
ranked retrieval. It picks a label, never chunks, query or count. In a space,
Ask's question check asks the same thing in its one call (``OVERVIEW_RULE``),
so this classifier runs only when that verdict is missing or for other text.
"""

from __future__ import annotations

import logging

from . import check_memo

logger = logging.getLogger(__name__)

#: Answerable from the most relevant few chunks; what every failure degrades to.
SPECIFIC = "specific"
#: About the documents AS A WHOLE (summary, overview, themes): needs breadth.
OVERVIEW = "overview"

MAX_TOKENS = 8


def wants_scope_verdict() -> bool:
    """True inside a request that would reuse a verdict from the question check."""
    return check_memo.memo_open()


def note_scope_verdict(question: str, overview: bool | None) -> None:
    """The question check's verdict for ``question`` (None = it gave none)."""
    if overview is not None:
        check_memo.note(check_memo.OVERVIEW, question, OVERVIEW if overview else SPECIFIC)


def scope_intent_for(question: str, *, llm=None) -> str:
    """The verdict the question check already gave for this exact text, else
    ``classify_scope_intent`` (remembered for the rest of the request)."""
    known = check_memo.recall(check_memo.OVERVIEW, question)
    if known is not None:
        return known
    intent = classify_scope_intent(question, llm=llm)
    check_memo.note(check_memo.OVERVIEW, question, intent)
    return intent


#: The same question, as a field of Ask's question check (``resolve._route_prompt``).
OVERVIEW_RULE = (
    "overview: true when answering requires reading the WHOLE collection of "
    "documents here: summaries of everything, overall themes, \"what is this "
    "about\", \"catch me up\", \"what have we been discussing\", the goals or "
    "direction of the collection as a whole. false when the answer lives in a few "
    "particular documents: facts, decisions, definitions, what one person said, "
    "what happened to one thing, including questions that say \"summarise\" but "
    "name a single topic, document or person.\n"
)

_PROMPT = """Classify what a search over a document collection must return to answer this question.

Answer with exactly one word:

specific - the answer lives in a few particular documents. Facts, decisions,
           definitions, what one person said, what happened to one thing.
           Includes questions that say "summarise" but name a single topic,
           document or person.
overview - the answer requires reading the whole collection. Summaries of
           everything, overall themes, "what is this about", "catch me up",
           "what have we been discussing", the goals or direction of the
           collection as a whole.

Question: {question}

One word:"""


def classify_scope_intent(question: str, *, llm=None, fail_open: bool = True) -> str:
    """Return ``SPECIFIC`` or ``OVERVIEW`` for ``question``.

    ``fail_open``: an outage returns ``SPECIFIC`` (ranked retrieval). Anything
    outside the closed set reads as ``SPECIFIC``.
    """
    text = (question or "").strip()
    if not text:
        return SPECIFIC

    if llm is None:
        from ..llm.factory import build_llm_provider

        llm = build_llm_provider()

    try:
        reply = llm.generate(_PROMPT.format(question=text), max_tokens=MAX_TOKENS)
    except Exception:  # noqa: BLE001
        logger.warning("scope intent classification failed", exc_info=True)
        if not fail_open:
            raise
        return SPECIFIC

    # Substring, not equality ("Answer: overview."). Fixed order, and the wider
    # read loses a tie: widening on a maybe is the costly change.
    lowered = (reply or "").strip().lower()
    if SPECIFIC in lowered:
        return SPECIFIC
    if OVERVIEW in lowered:
        return OVERVIEW
    logger.info("scope intent: unrecognised reply %r; reading as specific", lowered[:40])
    return SPECIFIC
