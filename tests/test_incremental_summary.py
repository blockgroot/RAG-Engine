"""Incremental-summarization tests (Phase 8, Part 1).

Deterministic unit tests (no DB/LLM/model — see tests/fakes.py). They prove the
running summary is updated *incrementally*:

- after the verbatim window fills, the summary is updated once every
  ``FOLD_EVERY`` turns (a third of the background calls), and the turns waiting
  for it are still read verbatim;
- each update's input is the existing summary plus those turns, so the
  per-update cost stays small and does not grow as the conversation gets longer.

The coherence / "early context still resolves after many rounds" property is
proven end-to-end against the real LLM + Notion data in test_conversation.py.
"""

from __future__ import annotations

from app.memory.base import FOLD_EVERY
from app.config.settings import MemorySettings, RagSettings, RecoverySettings, ReuseSettings
from app.rag.pipeline import RagPipeline
from app.rag.summary_fold import wait_for_pending_summary_folds
from .fakes import (
    InMemoryConversationStore,
    KeywordEmbedder,
    RecordingLLM,
    RecordingVectorStore,
)

ORG = "org-1"
WINDOW = 3


def _count_folded_turns(summary_prompt: str) -> int:
    """How many turns a summary-update prompt folds in == its 'User:' occurrences.

    The canned existing-summary text contains no 'User:' marker, so every 'User:'
    in the prompt is a turn in its NEW TURNS block.
    """
    return summary_prompt.count("User:")


def _drive(n_turns: int):
    llm = RecordingLLM(rewrite="How many paid annual leave days do we get?")
    store = RecordingVectorStore(ORG, content="leave: full-time employees get 25 days")
    memory = InMemoryConversationStore()
    pipe = RagPipeline(
        llm=llm,
        embedder=KeywordEmbedder(),
        store=store,
        settings=RagSettings(top_k=5, similarity_threshold=0.35, fallback_response="idk"),
        memory=memory,
        web_search=None,
        memory_settings=MemorySettings(recent_turns=WINDOW),
        retriever=None,
        reuse_settings=ReuseSettings(enabled=False),  # isolate summarization behaviour
        recovery_settings=RecoverySettings(enabled=False),
    )
    cid = memory.create_conversation(ORG)
    for i in range(n_turns):
        pipe.answer(f"leave question number {i}?", ORG, conversation_id=cid)
    # Phase 15: folds run in the background — drain before asserting.
    wait_for_pending_summary_folds(timeout=5.0)
    return llm, memory, cid


def test_summary_folds_every_three_turns_past_the_window():
    # 8 turns, window of 3: turns 0..4 leave the window. 0..2 are folded in ONE
    # call (after turn 6); 3..4 wait for the next fold, read verbatim meanwhile.
    llm, memory, cid = _drive(8)

    assert len(llm.summary_prompts) == 1, "one background call per three turns"
    assert _count_folded_turns(llm.summary_prompts[0]) == FOLD_EVERY
    # Folded turns are KEPT, not deleted: the transcript is the person's record.
    assert len(memory.get_turns(cid)) == 8
    assert memory.get_summary(cid) is not None
    assert memory.get_folded_through(cid) == FOLD_EVERY - 1


def test_turns_waiting_for_a_fold_are_still_read_verbatim():
    # Nothing leaves the rewrite's view while a fold waits: 5 turns, window 3,
    # nothing folded yet, so all five are context.
    llm, memory, cid = _drive(5)
    assert llm.summary_prompts == []
    assert [t.turn_index for t in memory.get_context(cid, WINDOW).recent_turns] == [0, 1, 2, 3, 4]
    # ...and once folded, only the window is verbatim beside the summary.
    _, memory, cid = _drive(6)
    context = memory.get_context(cid, WINDOW)
    assert context.summary is not None
    assert [t.turn_index for t in context.recent_turns] == [3, 4, 5]


def test_each_fold_takes_three_turns_and_input_does_not_grow():
    # The cost guarantee: every update's input is the summary + three turns,
    # however long the conversation has become.
    llm, memory, cid = _drive(12)

    folded = [_count_folded_turns(p) for p in llm.summary_prompts]
    assert folded == [FOLD_EVERY] * 3, folded
    # From the second update on the input is the same size every time.
    steady = [len(p) for p in llm.summary_prompts[1:]]
    assert len(set(steady)) == 1, (
        f"steady-state summary-update input size must stay constant, saw {steady}"
    )


def test_no_summary_before_the_window_fills():
    # With 3 turns and a window of 3, nothing has fallen out yet -> no summary.
    llm, memory, cid = _drive(WINDOW)
    assert llm.summary_prompts == []
    assert memory.get_summary(cid) is None
    assert len(memory.get_turns(cid)) == WINDOW


def test_a_long_conversation_keeps_every_turn_for_the_transcript():
    """The reason the fold stopped deleting: history has to be readable.

    With a window of 3, a ten-turn chat used to keep its last three messages
    and lose the other seven -- so a history page would have drawn a
    conversation that looks complete and is not.
    """
    _, memory, cid = _drive(10)

    turns = memory.get_turns(cid)
    assert [t.turn_index for t in turns] == list(range(10))
    # ...and the fold still knows where it got to, so it never re-folds:
    # indices 0..6 left the window, 0..5 are folded in two calls.
    assert memory.get_folded_through(cid) == 5
