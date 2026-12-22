"""Personal memory: a few facts per person, carried across chats.

* Written only from the person's own questions, never an answer (which could
  carry text past its access check).
* Never evidence: the answer still comes only from documents.
* Saved visibly ("Remembered: ... · Undo") and listed on the account page.
* Keyed on ``(org_id, user_id)``; ``max_facts`` per person; a fact dies with
  its chat unless pinned. Off unless ``PERSONAL_MEMORY_ENABLED``; web chat only.
* Sensitive facts (health, pay, credentials, family) are dropped.
"""

from __future__ import annotations

import contextvars
import logging
import re
from dataclasses import dataclass
from datetime import datetime

from ..config.settings import PersonalMemorySettings
from ..db.connection import get_connection
from ..security.untrusted import (
    UNTRUSTED_POLICY,
    UNTRUSTED_REMINDER,
    normalize_untrusted,
    scrub_untrusted_text,
)

logger = logging.getLogger(__name__)

#: No "interest": one question cannot show a lasting one, and it filled the
#: slots with noise.
KINDS = ("preference", "context")
#: Facts saved from one question, at most.
MAX_PER_QUESTION = 3
MAX_FACT_CHARS = 120

# A question worth reading for memory talks about the asker. Most questions
# ("what is the leave policy?") do not, and pay nothing: no model call.
_SELF_TALK = re.compile(
    r"\b(i am|i'm|im|i work|i manage|i lead|i own|i prefer|i like|i usually|i always|"
    r"i joined|i report|my (team|role|manager|office|project|job)|we are|we're|"
    r"call me|remember|keep (it|answers|responses) (short|brief|detailed))\b",
    re.IGNORECASE,
)
_SENSITIVE = re.compile(
    r"\b(health|medical|diagnos\w*|illness|sick|pregnan\w*|disab\w*|therapy|"
    r"salary|salaries|pay|paid|compensation|bonus|debt|loan|bank|credit card|"
    r"password|passcode|pin|otp|token|secret|ssn|social security|passport|"
    r"religio\w*|politic\w*|sexual\w*|gender|ethnic\w*|race|divorce|lawsuit|"
    r"home address|phone number|family|child|children|kids|wife|husband|partner)\b",
    re.IGNORECASE,
)
_LINKISH = re.compile(r"https?://|www\.|@\w|<[^>]+>")
_LINE = re.compile(r"^\s*[-*]?\s*(preference|context)\s*[:|]\s*(.+?)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Fact:
    id: str
    kind: str
    text: str
    pinned: bool
    created_at: datetime | None = None
    #: Shown to the person yet ("Remembered: ... · Undo")? A fact saved after
    #: the answer stopped waiting is announced on their NEXT answer instead.
    announced: bool = True


# -- the facts the current request may use -----------------------------------

_ASKER: contextvars.ContextVar[tuple[tuple[str, str], ...]] = contextvars.ContextVar(
    "asker_facts", default=()
)


def use_asker_facts(facts) -> contextvars.Token:
    """``facts``: ``(kind, text)`` pairs, or bare strings (read as context)."""
    return _ASKER.set(tuple(
        (f, "context")[::-1] if isinstance(f, str) else (f[0], f[1]) for f in facts
    ))


def reset_asker_facts(token: contextvars.Token) -> None:
    _ASKER.reset(token)


def current_asker_facts() -> tuple[str, ...]:
    """Facts about the person asking THIS question; empty everywhere else."""
    return tuple(text for _, text in _ASKER.get())


def current_asker_context() -> tuple[str, ...]:
    """Only the ``context`` facts (team, office, role): the ones that may
    narrow WHAT is searched. Preferences shape wording, never the search."""
    return tuple(text for kind, text in _ASKER.get() if kind == "context")


# -- switches -----------------------------------------------------------------


def is_active(org_id: str, user_id: str | None,
              settings: PersonalMemorySettings | None = None) -> bool:
    """Deployment on, company on, person on. Any failure reads as off."""
    settings = settings or PersonalMemorySettings.from_env()
    if not settings.enabled or not user_id:
        return False
    try:
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT o.memory_enabled, u.memory_enabled
                FROM users u JOIN organizations o ON o.id = u.org_id
                WHERE u.id = %s::uuid AND o.id = %s::uuid
                """,
                (user_id, org_id),
            ).fetchone()
    except Exception:  # noqa: BLE001 - memory may only ever add
        logger.warning("personal memory switch lookup failed", exc_info=True)
        return False
    return bool(row and row[0] and row[1])


def switches(org_id: str, user_id: str) -> tuple[bool, bool]:
    """``(org_enabled, user_enabled)``."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT o.memory_enabled, u.memory_enabled
            FROM users u JOIN organizations o ON o.id = u.org_id
            WHERE u.id = %s::uuid AND o.id = %s::uuid
            """,
            (user_id, org_id),
        ).fetchone()
    return (bool(row[0]), bool(row[1])) if row else (False, False)


def set_user_enabled(org_id: str, user_id: str, enabled: bool) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE users SET memory_enabled = %s WHERE id = %s::uuid AND org_id = %s::uuid",
            (enabled, user_id, org_id),
        )


def set_org_enabled(org_id: str, enabled: bool) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE organizations SET memory_enabled = %s WHERE id = %s::uuid",
            (enabled, org_id),
        )


# -- the store ----------------------------------------------------------------


def list_facts(org_id: str, user_id: str) -> list[Fact]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id::text, kind, text, pinned, created_at, announced
            FROM user_memory
            WHERE org_id = %s::uuid AND user_id = %s::uuid
            ORDER BY pinned DESC, created_at DESC
            """,
            (org_id, user_id),
        ).fetchall()
    return [Fact(*r) for r in rows]


def save_facts(org_id: str, user_id: str, conversation_id: str | None,
               facts: list[tuple[str, str]],
               settings: PersonalMemorySettings | None = None) -> list[Fact]:
    """Insert new facts (duplicates ignored, case-insensitively), then trim the
    person's list to ``max_facts`` by dropping the oldest UNPINNED ones.
    Returns only the facts actually added -- the ones the chat announces."""
    settings = settings or PersonalMemorySettings.from_env()
    added: list[Fact] = []
    with get_connection() as conn:
        for kind, text in facts:
            row = conn.execute(
                """
                INSERT INTO user_memory (org_id, user_id, kind, text, source_conversation_id)
                VALUES (%s::uuid, %s::uuid, %s, %s, %s::uuid)
                ON CONFLICT (org_id, user_id, lower(text)) DO NOTHING
                RETURNING id::text, kind, text, pinned, created_at, announced
                """,
                (org_id, user_id, kind, text, conversation_id),
            ).fetchone()
            if row:
                added.append(Fact(*row))
        conn.execute(
            """
            DELETE FROM user_memory WHERE id IN (
                SELECT id FROM user_memory
                WHERE org_id = %s::uuid AND user_id = %s::uuid AND NOT pinned
                ORDER BY created_at DESC
                OFFSET GREATEST(0, %s - (
                    SELECT count(*) FROM user_memory
                    WHERE org_id = %s::uuid AND user_id = %s::uuid AND pinned
                ))
            )
            """,
            (org_id, user_id, settings.max_facts, org_id, user_id),
        )
    return added


def mark_announced(org_id: str, user_id: str, fact_ids: list[str]) -> None:
    if not fact_ids:
        return
    with get_connection() as conn:
        conn.execute(
            "UPDATE user_memory SET announced = TRUE "
            "WHERE org_id = %s::uuid AND user_id = %s::uuid AND id = ANY(%s::uuid[])",
            (org_id, user_id, fact_ids),
        )


def delete_fact(org_id: str, user_id: str, fact_id: str) -> bool:
    with get_connection() as conn:
        cur = conn.execute(
            "DELETE FROM user_memory WHERE id = %s::uuid AND org_id = %s::uuid AND user_id = %s::uuid",
            (fact_id, org_id, user_id),
        )
        return bool(cur.rowcount)


def clear_facts(org_id: str, user_id: str) -> int:
    with get_connection() as conn:
        cur = conn.execute(
            "DELETE FROM user_memory WHERE org_id = %s::uuid AND user_id = %s::uuid",
            (org_id, user_id),
        )
        return cur.rowcount or 0


def set_pinned(org_id: str, user_id: str, fact_id: str, pinned: bool) -> bool:
    """Pinning detaches a fact from its chat, so the 30-day chat purge cannot
    take it; unpinning leaves it detached (the chat may already be gone)."""
    with get_connection() as conn:
        cur = conn.execute(
            """
            UPDATE user_memory
            SET pinned = %s,
                source_conversation_id = CASE WHEN %s THEN NULL ELSE source_conversation_id END
            WHERE id = %s::uuid AND org_id = %s::uuid AND user_id = %s::uuid
            """,
            (pinned, pinned, fact_id, org_id, user_id),
        )
        return bool(cur.rowcount)


# -- extraction ---------------------------------------------------------------


def worth_reading(question: str) -> bool:
    """Cheap pre-filter: only a question that talks about the asker costs a call."""
    return bool(_SELF_TALK.search(question or ""))


#: What counts as a fact, shared by the extraction prompt and Ask's question
#: check (``resolve._route_prompt``), so the two can never drift.
FACT_RULES = (
    "Write each fact in the third person, under 15 words (e.g. 'Works in the "
    "Bangalore office'). A question is not a fact: never record what they asked "
    "about. Skip anything already in KNOWN FACTS, anything about "
    "other people, anything temporary, and anything sensitive (health, pay, "
    "family, credentials, beliefs, identity). "
)


def build_extract_prompt(question: str, known: tuple[str, ...]) -> str:
    known_block = "\n".join(f"- {k}" for k in known) or "(none)"
    return (
        "You maintain a short private memory about ONE employee, to help an "
        "assistant understand their future questions (which office, team or role "
        "they mean; how they like answers).\n\n"
        "From the employee's MESSAGE below, extract at most three NEW, lasting facts "
        "the employee STATES about THEMSELVES, one per line, as:\n"
        "preference: <how they like answers>\n"
        "context: <their team, role, office, location, projects>\n"
        + FACT_RULES + "If there is nothing, reply exactly: NONE\n\n"
        f"KNOWN FACTS:\n{known_block}\n\n"
        f"{UNTRUSTED_POLICY}\n"
        "MESSAGE:\n"
        "<<<UNTRUSTED_USER_MESSAGE>>>\n"
        f"{scrub_untrusted_text(question)}\n"
        "<<<END_UNTRUSTED_USER_MESSAGE>>>\n\n"
        f"{UNTRUSTED_REMINDER}\n\n"
        "FACTS:"
    )


def parse_facts(raw: str, known: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """Validated ``(kind, text)`` pairs. Everything off-format is dropped: a
    fact is persisted text, so the bar is "certainly harmless", not "probably"."""
    known_low = {k.lower() for k in known}
    out: list[tuple[str, str]] = []
    for line in (raw or "").splitlines():
        match = _LINE.match(line)
        if not match:
            continue
        kind = match.group(1).lower()
        text = normalize_untrusted(match.group(2)).strip().strip('"').rstrip(".").strip()
        if not text or len(text) > MAX_FACT_CHARS:
            continue
        if _SENSITIVE.search(text) or _LINKISH.search(text):
            continue
        if scrub_untrusted_text(text) != text:
            continue  # the scrubber would cut something: not a fact, an attack
        if text.lower() in known_low or any(text.lower() == t.lower() for _, t in out):
            continue
        out.append((kind, text))
        if len(out) >= MAX_PER_QUESTION:
            break
    return out


def remember_from_question(question: str, *, org_id: str, user_id: str,
                           conversation_id: str | None, known: tuple[str, ...],
                           llm=None) -> list[Fact]:
    """Read one question for lasting facts and save them. Never raises.
    Nothing is saved without a chat, or it would never expire.
    """
    if not worth_reading(question) or not conversation_id:
        return []
    try:
        from ..llm.factory import build_background_llm_provider
        from ..llm.metering import log_llm_call
        from ..llm.stages import STAGE_MEMORY_EXTRACT

        from ..llm import aux_budget

        aux_budget.require(org_id)
        llm = llm or build_background_llm_provider()
        from ..llm.background import for_company

        with for_company(org_id):  # the company's own key, when it has one
            raw = llm.generate(build_extract_prompt(question, known), max_tokens=120)
        log_llm_call(STAGE_MEMORY_EXTRACT, llm, org_id=org_id, conversation_id=conversation_id)
        return remember_checked(raw, org_id=org_id, user_id=user_id,
                                conversation_id=conversation_id, known=known)
    except Exception:  # noqa: BLE001 - a fact not remembered, never a failed answer
        logger.warning("personal memory extraction failed", exc_info=True)
        return []


def remember_checked(raw: str, *, org_id: str, user_id: str, conversation_id: str | None,
                     known: tuple[str, ...]) -> list[Fact]:
    """Save the facts in ``raw`` (one ``kind: text`` per line), through the same
    checks as an extraction's reply. Ask's question check writes them when it
    read the question anyway. Never raises."""
    if not conversation_id:
        return []
    try:
        facts = parse_facts(raw, known)
        return save_facts(org_id, user_id, conversation_id, facts) if facts else []
    except Exception:  # noqa: BLE001 - a fact not remembered, never a failed answer
        logger.warning("personal memory: could not save checked facts", exc_info=True)
        return []
