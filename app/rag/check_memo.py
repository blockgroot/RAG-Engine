"""What Ask's question check already worked out in this request.

The check (``resolve.classify_route``) runs first on every routed question. When
the edge (web chat, Slack) opens a memo, the check also answers a few of the
pipeline's own small questions in that one call: "about the whole collection?",
the follow-up rewrite, the split into sub-questions, and personal facts. The
pipeline reuses an answer only for exactly the same text; anything missing is
asked by its own call, as before.
"""

from __future__ import annotations

import contextvars
from typing import NamedTuple

OVERVIEW = "overview"
STANDALONE = "standalone"
PARTS = "parts"
FACTS = "facts"
#: Set by the edge, read by the check: the asker's known facts, when personal
#: memory wants this question read (the check then also returns new facts).
FACTS_WANTED = "facts-wanted"
#: Set by the edge, read by the check: the conversation the rewrite would see.
CONVERSATION = "conversation"


class FollowUp(NamedTuple):
    """What the follow-up rewrite reads: the running summary, the recent turns
    ``(question, answer)`` and the asker's remembered facts."""

    summary: str | None
    recent: list[tuple[str, str]]
    asker: tuple[str, ...]


_MEMO: contextvars.ContextVar[dict | None] = contextvars.ContextVar("check_memo", default=None)


def open_check_memo() -> contextvars.Token:
    return _MEMO.set({})


def close_check_memo(token: contextvars.Token) -> None:
    _MEMO.reset(token)


def memo_open() -> bool:
    """True inside a request that would reuse what the question check said."""
    return _MEMO.get() is not None


def _key(kind: str, text: str) -> tuple[str, str]:
    return kind, " ".join((text or "").lower().split())


def note(kind: str, text: str, value) -> None:
    """Remember ``value`` for ``text`` (None is never stored: "not said")."""
    memo = _MEMO.get()
    if memo is not None and value is not None:
        memo[_key(kind, text)] = value


def recall(kind: str, text: str):
    """What was noted for exactly this text, else None."""
    memo = _MEMO.get()
    return None if memo is None else memo.get(_key(kind, text))
