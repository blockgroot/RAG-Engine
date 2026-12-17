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
_OPTION_RE = re.compile(r"^\s*[-*•]\s*(.+?)\s*\[(\d+)\]\s*$")
_LINK_RE = re.compile(r"://|www\.|<|>|@|\[|\]")

MIN_OPTIONS, MAX_OPTIONS = 2, 5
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


def is_tagged(raw: str) -> bool:
    return bool(_TAG_RE.match(raw or ""))


def _squashed(text: str) -> str:
    return " ".join(text.lower().split())


def parse(raw: str, contexts: list[str]) -> AskBack | None:
    """The verified ask-back in ``raw``, or None (then it is a refusal).

    The question is the first line; every other non-blank line must be an
    option ``- name [n]`` whose name sits in block ``n`` as written (case and
    spacing aside). 2 to 5 distinct options, no links or markup."""
    match = _TAG_RE.match(raw or "")
    if not match:
        return None
    lines = [line for line in match.group(1).splitlines() if line.strip()]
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
