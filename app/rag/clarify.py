"""Mode Q: the answer asks back "which one?" instead of mixing or guessing.

Behind ``RAG_ASK_WHICH`` (off). The model's reply is kept only when code can
verify it: every option is copied word for word from the CONTEXT block it
names, so an option is never the model's invention and never something the
asker could not read (CONTEXT is already their visible passages). Anything
that does not verify is a refusal, the path that existed before. No model
call of its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..security.untrusted import scrub_untrusted_text

_TAG_RE = re.compile(r"^\s*MODE:\s*Q\s*\n+(.*)", re.IGNORECASE | re.DOTALL)
#: A tag on its own line after a short lead-in ("Rather than guess, I'll ask."),
#: as `pipeline._parse_tagged_mode` accepts for A/B/C; the lead-in is dropped.
_LATE_TAG_RE = re.compile(r"^[ \t]*MODE:[ \t]*Q[ \t]*\n+", re.IGNORECASE | re.MULTILINE)
_LEAD_IN_CHARS = 400
_OPTION_RE = re.compile(r"^\s*[-*•]\s*(.+?)\s*\[(\d+)\]\s*$")
_LINK_RE = re.compile(r"://|www\.|<|>|@|\[|\]")

#: Seven leave types is a real policy (Haiku listed 7 on staging): a cut list
#: would look complete, so the bound is wide and a longer one is refused.
MIN_OPTIONS, MAX_OPTIONS = 2, 8
MAX_OPTION_CHARS = 60
MAX_QUESTION_CHARS = 200


@dataclass(frozen=True)
class AskBack:
    question: str
    options: tuple[str, ...]

    def text(self) -> str:
        """What is shown and stored: the question and its options as a list,
        so Slack and a reopened chat read it whole, and "the first one" is a
        follow-up the rewrite can resolve."""
        return self.question + "\n\n" + "\n".join(f"- {o}" for o in self.options)


def _body(raw: str) -> str | None:
    """What follows the ``MODE: Q`` tag, or None when the reply is not one."""
    raw = raw or ""
    match = _TAG_RE.match(raw)
    if match:
        return match.group(1)
    late = _LATE_TAG_RE.search(raw, 0, _LEAD_IN_CHARS + 20)
    if late and late.start() <= _LEAD_IN_CHARS:
        return raw[late.end():]
    return None


def is_tagged(raw: str) -> bool:
    return _body(raw) is not None


def _squashed(text: str) -> str:
    return " ".join(text.lower().split())


def parse(raw: str, contexts: list[str]) -> AskBack | None:
    """The verified ask-back in ``raw``, or None (then it is a refusal).

    The question is the first line; every other non-blank line must be an
    option ``- name [n]`` whose name sits in block ``n`` as written (case and
    spacing aside). 2 to 8 distinct options, no links or markup."""
    body = _body(raw)
    if body is None:
        return None
    lines = [line for line in body.splitlines() if line.strip()]
    if len(lines) < 1 + MIN_OPTIONS:
        return None
    question = lines[0].strip()
    if (not question or len(question) > MAX_QUESTION_CHARS or _LINK_RE.search(question)
            or _OPTION_RE.match(question)):
        return None
    options: list[str] = []
    for line in lines[1:]:
        option = _OPTION_RE.match(line)
        if option is None:
            return None
        name, block = option.group(1).strip(" *_`\"'"), int(option.group(2))
        if (not name or len(name) > MAX_OPTION_CHARS or _LINK_RE.search(name)
                or not 1 <= block <= len(contexts)
                or _squashed(name) not in _squashed(scrub_untrusted_text(contexts[block - 1]))):
            return None
        if _squashed(name) not in {_squashed(o) for o in options}:
            options.append(name)
    if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
        return None
    return AskBack(question, tuple(options))
