"""Listing, reading and deleting a person's own conversations, and the Ask a
friend record each refused turn keeps in ``meta``.

Apart from `pg_store.ConversationStore` (the pipeline's working memory, which
knows no users). Everything here is scoped `(org_id, user_id, workspace_id)`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..db.connection import get_connection

#: How long a conversation survives; the UI states the same number. The
#: sweep is the only cap: a live chat off the end of a capped list would be
#: unreachable and undeletable.
DEFAULT_CONVERSATION_TTL_DAYS = 30


@dataclass(frozen=True)
class ConversationSummaryRow:
    id: str
    #: The person's title, else the first question. Never generated.
    title: str | None
    turn_count: int
    attachment_count: int
    created_at: datetime
    last_activity_at: datetime
    pinned: bool = False
    #: True when ``title`` is the person's own, so the UI can offer a reset.
    renamed: bool = False


#: Past this a stored chart keeps its bars and drops hover rows (read on
#: every reopen).
MAX_CHART_BYTES = 200_000


def chart_for_storage(panel, period) -> dict | None:
    """What a turn keeps of the chart it drew. None when nothing was drawn
    (``points`` None means the panel failed; empty means nothing to draw)."""
    if not isinstance(panel, dict) or not panel.get("points"):
        return None
    stored = {"panel": panel, "period": period}
    if len(json.dumps(stored, default=str)) > MAX_CHART_BYTES:
        stored = {"panel": {**panel, "details": []}, "period": period}
    return json.loads(json.dumps(stored, default=str))


#: What a reopened answer needs to draw its provenance pill. Counts, not
#: content: the passages themselves are never stored on the turn.
_META_KEYS = (
    "source", "agent", "connected_providers", "attachments", "live_sources", "model",
    # Ask a friend: offered on this refused turn, and to whom it went (one person).
    "ask_friend", "ask_friend_sent",
    # A "Which one?" reply's options ({label, ask}), so a reopened chat keeps its picker.
    "choices",
)


def meta_for_storage(payload: dict) -> dict:
    """The provenance pill's inputs from a ``done`` payload."""
    meta = {k: payload.get(k) for k in _META_KEYS if payload.get(k) not in (None, [], "")}
    meta["citation_count"] = len(payload.get("citations") or [])
    return json.loads(json.dumps(meta, default=str))


def meta_for_history(raw) -> dict | None:
    """The stored pill, or None for anything that is not one."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict) or not isinstance(raw.get("source"), str):
        return None
    out = {k: raw[k] for k in _META_KEYS if k in raw}
    count = raw.get("citation_count")
    out["citation_count"] = count if isinstance(count, int) else 0
    return out


def set_last_turn_meta(conversation_id: str, question: str, meta: dict) -> int | None:
    """Label the latest turn, only if it is this question's (a failed save
    must not label the turn before it). Returns its ``turn_index`` (None when
    nothing matched), so the live answer can name its turn (Ask a friend).
    """
    with get_connection() as conn:
        row = conn.execute(
            """
            UPDATE conversation_turns SET meta = %s::jsonb
            WHERE conversation_id = %s::uuid
              AND question = %s
              AND turn_index = (SELECT MAX(turn_index) FROM conversation_turns
                                WHERE conversation_id = %s::uuid)
            RETURNING turn_index
            """,
            (json.dumps(meta), conversation_id, question, conversation_id),
        ).fetchone()
        conn.commit()
    return int(row[0]) if row else None


_ASKER_TURN = """
    FROM conversations c
    WHERE c.id = t.conversation_id
      AND t.conversation_id = %s::uuid
      AND c.org_id = %s::uuid
      AND c.user_id = %s::uuid
      AND t.turn_index = %s
"""


def claim_ask_friend(
    *, conversation_id: str, org_id: str, user_id: str, turn_index: int, entry: dict,
    replace_unknown: bool = False,
) -> bool:
    """Record that this refused turn went to one colleague. One conditional UPDATE:
    a second send (double click, another tab) finds the key set and gets False, so
    exactly one is delivered. Only the asker's own turn, only one offered Ask a friend.
    By ``turn_index``: Deep analysis re-asks the same question, so the text names no one turn.
    ``replace_unknown``: the asker chose to send again after an UNKNOWN outcome; only
    that record may be replaced, never one that was delivered.
    """
    free = (
        "(t.meta->'ask_friend_sent'->>'status') = 'unknown'" if replace_unknown
        else "NOT (t.meta ? 'ask_friend_sent')"
    )
    with get_connection() as conn:
        row = conn.execute(
            "UPDATE conversation_turns t SET meta = jsonb_set(t.meta, '{ask_friend_sent}', %s::jsonb)"
            + _ASKER_TURN
            + " AND coalesce((t.meta->>'ask_friend')::boolean, false)"
            f" AND {free} RETURNING 1",
            (json.dumps(entry), conversation_id, org_id, user_id, turn_index),
        ).fetchone()
        conn.commit()
    return row is not None


def set_ask_friend_status(
    *, conversation_id: str, org_id: str, user_id: str, turn_index: int, status: str,
    **fields,
) -> None:
    """Set the record's status (``sent``/``unknown`` after sending), merging ``fields``
    (the Slack DM it went to, or the saved answer's ``answer_id``). Only the asker's turn."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE conversation_turns t SET meta = jsonb_set(t.meta, '{ask_friend_sent}', "
            "(t.meta->'ask_friend_sent') || %s::jsonb)"
            + _ASKER_TURN + " AND t.meta ? 'ask_friend_sent'",
            (json.dumps({**fields, "status": status}), conversation_id, org_id, user_id, turn_index),
        )
        conn.commit()


#: A colleague's reply is noticed for this long after the note went out.
REPLY_WATCH_DAYS = 7


@dataclass(frozen=True)
class AskFriendWatch:
    """A sent note waiting for its reply in one Slack DM."""

    conversation_id: str
    user_id: str
    turn_index: int
    record: dict


def ask_friend_watches(org_id: str, dm: str) -> list[AskFriendWatch]:
    """Notes this company sent into Slack DM ``dm`` (``TEAM:CHANNEL``) still waiting
    for a reply, or for a reply that answers (no share offer yet). Index-only on
    ``dm``; the org filter keeps a team id from naming another company's notes."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT t.conversation_id::text, c.user_id::text, t.turn_index, t.meta->'ask_friend_sent' "
            "FROM conversation_turns t JOIN conversations c ON c.id = t.conversation_id "
            "WHERE t.meta->'ask_friend_sent' ? 'dm' AND t.meta->'ask_friend_sent'->>'dm' = %s "
            "AND c.org_id = %s::uuid AND NOT (t.meta->'ask_friend_sent' ? 'answer_id') "
            "AND (t.meta->'ask_friend_sent'->>'at')::timestamptz > now() - make_interval(days => %s)",
            (dm, org_id, REPLY_WATCH_DAYS),
        ).fetchall()
    return [AskFriendWatch(r[0], r[1], int(r[2]), r[3] or {}) for r in rows]


def record_ask_friend_reply(
    *, conversation_id: str, org_id: str, user_id: str, turn_index: int, link: str | None,
    text: str | None = None,
) -> bool:
    """The colleague replied: keep when and where. A Slack reply's words are never
    kept; ``text`` is an answer they wrote IN Handbook for the asker (an email note's
    answer page). Once per note (Slack resends an event it thinks we missed)."""
    reply = {"replied_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if link:
        reply["reply_link"] = link
    if text:
        reply["reply_text"] = text
    with get_connection() as conn:
        row = conn.execute(
            "UPDATE conversation_turns t SET meta = jsonb_set(t.meta, '{ask_friend_sent}', "
            "(t.meta->'ask_friend_sent') || %s::jsonb)"
            + _ASKER_TURN + " AND t.meta ? 'ask_friend_sent' "
            "AND NOT (t.meta->'ask_friend_sent' ? 'replied_at') RETURNING 1",
            (json.dumps(reply), conversation_id, org_id, user_id, turn_index),
        ).fetchone()
        conn.commit()
    return row is not None


def mark_ask_friend_seen(*, conversation_id: str, org_id: str, user_id: str, turn_index: int) -> None:
    """The asker opened the reply: it leaves the bell."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE conversation_turns t SET meta = jsonb_set(t.meta, '{ask_friend_sent,reply_seen}', 'true')"
            + _ASKER_TURN + " AND t.meta->'ask_friend_sent' ? 'replied_at'",
            (conversation_id, org_id, user_id, turn_index),
        )
        conn.commit()


def unseen_ask_friend_replies(org_id: str, user_id: str, limit: int = 20) -> list[dict]:
    """This person's notes a colleague replied to that they have not opened, newest first."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT t.conversation_id::text, t.turn_index, t.question, t.meta->'ask_friend_sent' "
            "FROM conversations c JOIN conversation_turns t ON t.conversation_id = c.id "
            "WHERE c.org_id = %s::uuid AND c.user_id = %s::uuid "
            "AND t.meta->'ask_friend_sent' ? 'replied_at' "
            "AND NOT coalesce((t.meta->'ask_friend_sent'->>'reply_seen')::boolean, false) "
            "ORDER BY t.meta->'ask_friend_sent'->>'replied_at' DESC LIMIT %s",
            (org_id, user_id, limit),
        ).fetchall()
    return [{"conversation_id": r[0], "turn_index": int(r[1]), "question": r[2], **(r[3] or {})}
            for r in rows]


def release_ask_friend(*, conversation_id: str, org_id: str, user_id: str, turn_index: int) -> None:
    """Undo a claim whose delivery failed, so the asker can send again."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE conversation_turns t SET meta = t.meta - 'ask_friend_sent'" + _ASKER_TURN,
            (conversation_id, org_id, user_id, turn_index),
        )
        conn.commit()


def chart_for_history(raw) -> dict | None:
    """The stored chart, or None for anything that is not one."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict) or not isinstance(raw.get("panel"), dict):
        return None
    if not isinstance(raw["panel"].get("points"), list):
        return None
    return {"panel": raw["panel"], "period": raw.get("period") or None}


def cited_for_history(raw) -> list[dict]:
    """The stored source list; a url that is not http(s) is cleared, so a bad
    row never becomes a link.
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        n = item.get("n")
        doc = item.get("document_id")
        if isinstance(n, bool) or not isinstance(n, int) or not isinstance(doc, str) or not doc:
            continue
        url = item.get("url")
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            url = None
        title = item.get("title")
        provider = item.get("provider")
        out.append({
            "n": n,
            "document_id": doc,
            "title": title if isinstance(title, str) and title else None,
            "provider": provider if isinstance(provider, str) and provider else None,
            "url": url,
        })
    return out


@dataclass(frozen=True)
class ConversationTurnRow:
    turn_index: int
    question: str
    answer: str
    created_at: datetime
    cited: list = field(default_factory=list)
    chart: dict | None = None
    meta: dict | None = None


def list_conversations(
    *, org_id: str, user_id: str, workspace_id: str | None
) -> list[ConversationSummaryRow]:
    """This person's chats in this scope, most recently used first, uncapped
    (see ``DEFAULT_CONVERSATION_TTL_DAYS``). Empty chats are omitted; the
    TTL still sweeps them.
    """
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT c.id::text,
                   coalesce(c.title, (SELECT t.question FROM conversation_turns t
                     WHERE t.conversation_id = c.id
                     ORDER BY t.turn_index LIMIT 1)),
                   (SELECT count(*) FROM conversation_turns t
                     WHERE t.conversation_id = c.id),
                   (SELECT count(*) FROM conversation_attachments a
                     WHERE a.conversation_id = c.id),
                   c.created_at,
                   coalesce(
                       (SELECT max(t.created_at) FROM conversation_turns t
                         WHERE t.conversation_id = c.id),
                       c.created_at
                   ) AS last_activity_at,
                   c.pinned_at IS NOT NULL,
                   c.title IS NOT NULL
            FROM conversations c
            WHERE c.org_id = %s::uuid
              AND c.user_id = %s::uuid
              AND c.workspace_id IS NOT DISTINCT FROM %s::uuid
              AND EXISTS (SELECT 1 FROM conversation_turns t
                           WHERE t.conversation_id = c.id)
            ORDER BY c.pinned_at DESC NULLS LAST, last_activity_at DESC
            """,
            (org_id, user_id, workspace_id),
        ).fetchall()
    return [
        ConversationSummaryRow(r[0], r[1], int(r[2]), int(r[3]), r[4], r[5], bool(r[6]), bool(r[7]))
        for r in rows
    ]


def get_conversation_turns(
    *, conversation_id: str, org_id: str, user_id: str, workspace_id: str | None
) -> list[ConversationTurnRow]:
    """The full transcript, oldest first (folded turns are kept)."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT t.turn_index, t.question, t.answer, t.created_at, t.cited, t.chart, t.meta
            FROM conversation_turns t
            JOIN conversations c ON c.id = t.conversation_id
            WHERE t.conversation_id = %s::uuid
              AND c.org_id = %s::uuid
              AND c.user_id = %s::uuid
              AND c.workspace_id IS NOT DISTINCT FROM %s::uuid
            ORDER BY t.turn_index
            """,
            (conversation_id, org_id, user_id, workspace_id),
        ).fetchall()
    return [
        ConversationTurnRow(int(r[0]), r[1], r[2], r[3], cited_for_history(r[4]),
                            chart_for_history(r[5]), meta_for_history(r[6]))
        for r in rows
    ]


def delete_last_turn_if(
    *, conversation_id: str, org_id: str, question: str, answer: str
) -> bool:
    """Remove the newest turn when it is exactly ``(question, answer)``.

    A connected answer retries a refusal already saved as a turn; this keeps
    one turn per question. The exact pair means no other turn is deleted.
    """
    with get_connection() as conn:
        row = conn.execute(
            """
            DELETE FROM conversation_turns t
            USING conversations c
            WHERE c.id = t.conversation_id
              AND t.conversation_id = %s::uuid
              AND c.org_id = %s::uuid
              AND t.question = %s AND t.answer = %s
              AND t.turn_index = (
                  SELECT MAX(turn_index) FROM conversation_turns
                  WHERE conversation_id = %s::uuid
              )
            RETURNING 1
            """,
            (conversation_id, org_id, question, answer, conversation_id),
        ).fetchone()
    return row is not None


def delete_conversation(
    *, conversation_id: str, org_id: str, user_id: str, workspace_id: str | None
) -> bool:
    """Delete one chat. True when a row went; False is a 404 for the caller.

    Turns, attachments and the last-retrieval row cascade. `user_id` is in
    the WHERE: without it this deletes someone else's chat.
    """
    with get_connection() as conn:
        row = conn.execute(
            "DELETE FROM conversations "
            "WHERE id = %s::uuid AND org_id = %s::uuid AND user_id = %s::uuid "
            "AND workspace_id IS NOT DISTINCT FROM %s::uuid "
            "RETURNING 1",
            (conversation_id, org_id, user_id, workspace_id),
        ).fetchone()
    return row is not None


#: Longer than any question a rail can show; a title is a label, not a note.
MAX_TITLE_CHARS = 120

_UNSET = object()


def update_conversation(
    *,
    conversation_id: str,
    org_id: str,
    user_id: str,
    workspace_id: str | None,
    title: str | None | object = _UNSET,
    pinned: bool | None = None,
) -> bool:
    """Rename or pin one of this person's chats. False is a 404 for the caller.

    A blank title clears it, so the chat is named by its first question again.
    Same owner predicate as ``delete_conversation``.
    """
    sets: list[str] = []
    params: list = []
    if title is not _UNSET:
        clean = " ".join(str(title or "").split())[:MAX_TITLE_CHARS] or None
        sets.append("title = %s")
        params.append(clean)
    if pinned is not None:
        sets.append("pinned_at = CASE WHEN %s THEN coalesce(pinned_at, now()) END")
        params.append(pinned)
    if not sets:
        return False
    with get_connection() as conn:
        row = conn.execute(
            f"UPDATE conversations SET {', '.join(sets)} "  # only the fixed strings above
            "WHERE id = %s::uuid AND org_id = %s::uuid AND user_id = %s::uuid "
            "AND workspace_id IS NOT DISTINCT FROM %s::uuid "
            "RETURNING 1",
            (*params, conversation_id, org_id, user_id, workspace_id),
        ).fetchone()
    return row is not None


def purge_expired_conversations(
    ttl_days: int = DEFAULT_CONVERSATION_TTL_DAYS,
) -> int:
    """Delete conversations past the retention horizon. Returns how many.

    Keyed on last activity, not creation. Ownerless rows age out the same way.
    """
    with get_connection() as conn:
        rows = conn.execute(
            """
            DELETE FROM conversations c
            WHERE coalesce(
                    (SELECT max(t.created_at) FROM conversation_turns t
                      WHERE t.conversation_id = c.id),
                    c.created_at
                  ) < now() - make_interval(days => %s)
            RETURNING 1
            """,
            (ttl_days,),
        ).fetchall()
    return len(rows)
