"""Number provenance: figures in an answer that no passage or the question holds.

Code only, no model call. A figure the model did not read is either its own sum
(12 + 5 = 17, fine) or invented; code cannot tell which, so a flagged answer is
sent to the audit rather than refused here. Comparison is by digits only
("1,20,000" == "120000", "25.0" == "25"); a figure written in words in the
source ("thirty") is flagged too, which costs one audit call, never an answer.
"""

from __future__ import annotations

import re

_FIGURE = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
# "1. " / "2) " opening a line is list numbering, not a figure.
_LIST_MARKER = re.compile(r"^[ \t]*\d+[.)][ \t]", re.MULTILINE)


def _norm(raw: str) -> str:
    digits = raw.replace(",", "").rstrip(".")
    if "." in digits:
        digits = digits.rstrip("0").rstrip(".")
    return digits.lstrip("0") or "0"


def _figures(text: str) -> set[str]:
    return {_norm(m.group()) for m in _FIGURE.finditer(_LIST_MARKER.sub(" ", text))}


def unbacked_figures(answer: str, sources: list[str]) -> list[str]:
    """Figures in ``answer`` (citations already stripped) found in no source."""
    seen: set[str] = set()
    for text in sources:
        seen |= _figures(text)
    return sorted(_figures(answer) - seen)


if __name__ == "__main__":
    assert unbacked_figures("You get 25 days.", ["leave: 25 days"]) == []
    assert unbacked_figures("You get 30 days.", ["leave: 25 days"]) == ["30"]
    assert unbacked_figures("Bonus is ₹1,20,000.", ["bonus 120000"]) == []
    assert unbacked_figures("1. Fill the form\n2. Wait", ["no numbers"]) == []
    print("ok")
