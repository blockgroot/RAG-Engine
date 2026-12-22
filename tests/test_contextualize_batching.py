"""Contextualizing is on our quota: chunks share a call, unchanged chunks make none."""

from __future__ import annotations

import re

from app.ingestion.contextualize import (
    BATCH_CHUNK_CHARS,
    chunk_key,
    context_prefixes,
    contextualize_chunks,
)


class _BatchLLM:
    """Answers every chunk a prompt fences, by number."""

    def __init__(self, skip: set[int] = frozenset()) -> None:
        self.calls = 0
        self.skip = skip

    def generate(self, prompt, *, max_tokens=None):
        self.calls += 1
        numbers = [int(n) for n in re.findall(r"^CHUNK (\d+):$", prompt, re.M)]
        if not numbers:
            return "A single chunk's context."
        return "\n".join(
            f"CHUNK {n}\nCONTEXT: Section {n} of the handbook.\nQUESTIONS:\n- What is {n}?"
            for n in numbers if n not in self.skip
        )


def test_eight_chunks_are_one_call_and_keep_their_order():
    llm = _BatchLLM()
    chunks = [f"chunk {i}" for i in range(8)]
    out = contextualize_chunks(llm, "doc", chunks, batch_size=8, hypothetical_questions=True)
    assert llm.calls == 1
    assert [o.rsplit("\n\n", 1)[1] for o in out] == chunks
    assert out[2].startswith("Section 3 of the handbook.")
    assert "What is 3?" in out[2]


def test_batches_split_by_size_and_by_text():
    llm = _BatchLLM()
    contextualize_chunks(llm, "doc", [f"c{i}" for i in range(10)], batch_size=4)
    assert llm.calls == 3
    llm = _BatchLLM()
    big = "x" * (BATCH_CHUNK_CHARS // 2 + 1)
    contextualize_chunks(llm, "doc", [big, big, big], batch_size=8)
    assert llm.calls == 3


def test_known_chunks_make_no_call():
    chunks = ["unchanged", "edited"]
    known = {chunk_key("unchanged", hypothetical_questions=False): "Stored context."}
    llm = _BatchLLM()
    got = context_prefixes(llm, "doc", chunks, batch_size=8, known=known)
    assert got[0] == "Stored context."
    assert llm.calls == 1 and got[1] is not None
    llm = _BatchLLM()
    assert context_prefixes(llm, "doc", ["unchanged"], known=known) == ["Stored context."]
    assert llm.calls == 0


def test_the_questions_flag_is_part_of_the_key():
    assert chunk_key("a", hypothetical_questions=True) != chunk_key("a", hypothetical_questions=False)


def test_a_chunk_missing_from_the_reply_is_stored_bare():
    out = contextualize_chunks(_BatchLLM(skip={2}), "doc", ["a", "b", "c"], batch_size=8)
    assert out[1] == "b"
    assert out[0].endswith("\n\na") and out[2].endswith("\n\nc")


def test_questions_off_drops_questions_from_a_batch_reply():
    out = contextualize_chunks(_BatchLLM(), "doc", ["a", "b"], batch_size=8)
    assert out[0] == "Section 1 of the handbook.\n\na"
