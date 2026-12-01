"""A colleague's Ask a friend answer, saved for everyone in the chat's scope.

Nothing is automatic: the asker suggests the answer (the colleague's own words,
which the asker may trim), the colleague agrees to share it (their reply was a
private DM), and the admin (company chat) or the space's owner (space chat)
approves it. Only then is it indexed, as one ``handbook`` document that every
tool's search admits beside its own (``vectorstore`` pins). Each step is one
conditional UPDATE on ``ask_friend_answers``, so people act days apart and a
double click never indexes twice. Declined, rejected and removed rows lose
their text at once.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from ..auth.credentials import get_live_connection_token
from ..auth.session import SessionClaims
from ..core.exceptions import ProviderError
from ..db import get_connection
from ..memory.conversations import get_conversation_turns, set_ask_friend_status
from ..security.rate_limit import limit_ask_friend
from ..sources.slack_utils import lookup_user_id, messages_after, open_dm, post_blocks
from . import slack_link
from .replies import _REPLY_SUBTYPES

logger = logging.getLogger(__name__)

#: ``documents.source_provider`` of an approved answer.
PROVIDER = "handbook"
#: The colleague's say lapses after this long; the suggestion is then dead.
FRIEND_DAYS = 14
MAX_ANSWER_CHARS = 4000
#: The colleague's messages read from the DM to fill the box (one page, bounded).
MAX_REPLY_MESSAGES = 20

#: Slack buttons on the bot's ask to the colleague (``api.slack_act`` routes them here).
SHARE, DECLINE = "afa_share", "afa_decline"

_COLS = ("a.id::text, a.org_id::text, a.workspace_id::text, a.conversation_id::text, a.turn_index, "
         "a.asker_id::text, a.friend_id::text, a.friend_name, a.question, a.answer, a.status, "
         "a.friend_slack, a.similar_to::text, a.edited, a.created_at, a.updated_at")
_LIVE_ASK = f"a.created_at > now() - make_interval(days => {FRIEND_DAYS})"


@dataclass(frozen=True)
class Answer:
    id: str
    org_id: str
    workspace_id: str | None
    conversation_id: str
    turn_index: int
    asker_id: str
    friend_id: str | None
    friend_name: str
    question: str
    answer: str
    status: str
    friend_slack: str | None
    similar_to: str | None
    edited: bool
    created_at: datetime
    updated_at: datetime


def _rows(sql: str, params: tuple) -> list[Answer]:
    with get_connection() as conn:
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
    return [Answer(*r) for r in rows]


def _is_id(value: str | None) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def get(org_id: str, answer_id: str) -> Answer | None:
    if not _is_id(answer_id):
        return None
    found = _rows(f"SELECT {_COLS} FROM ask_friend_answers a WHERE a.org_id = %s AND a.id = %s::uuid",
                  (org_id, answer_id))
    return found[0] if found else None


def _move(org_id: str, answer_id: str, frm: str, to: str, *, where: str = "", params: tuple = (),
          answer: str | None = None, edited: bool = False, decided_by: str | None = None) -> Answer | None:
    """``frm`` → ``to``, only if it is still ``frm``. Text goes when it ends unshared."""
    if not _is_id(answer_id):
        return None
    text = "''" if to in ("declined", "rejected", "removed") else ("%s" if answer is not None else "a.answer")
    sql = (f"UPDATE ask_friend_answers a SET status = %s, answer = {text}, "
           "edited = a.edited OR %s, decided_by = COALESCE(%s::uuid, a.decided_by), updated_at = now() "
           f"WHERE a.org_id = %s AND a.id = %s::uuid AND a.status = %s {where} RETURNING {_COLS}")
    values = (to, *((answer,) if answer is not None and text == "%s" else ()), edited, decided_by,
              org_id, answer_id, frm, *params)
    found = _rows(sql, values)
    return found[0] if found else None


# -- 1. the asker suggests it ----------------------------------------------------------

def _record(session: SessionClaims, body: dict) -> tuple[dict, object]:
    """The asker's sent note and its turn, or the HTTP refusal."""
    workspace_id = body.get("workspace_id") or None
    if workspace_id:
        from .service import _scope

        _scope(session, workspace_id)
    turn_index = body.get("turn_index")
    if not body.get("conversation_id") or not isinstance(turn_index, int) or isinstance(turn_index, bool):
        raise HTTPException(status_code=422, detail="conversation_id and turn_index are required")
    turns = get_conversation_turns(conversation_id=str(body["conversation_id"]), org_id=session.org_id,
                                   user_id=session.user_id, workspace_id=workspace_id)
    turn = next((t for t in turns if t.turn_index == turn_index), None)
    record = ((turn.meta or {}).get("ask_friend_sent") or {}) if turn else {}
    if record.get("status") != "sent" or not record.get("to_user_id"):
        raise HTTPException(status_code=404, detail="not_found")
    return record, turn


def colleague_reply(token: str, dm: str, friend_slack: str, after: str) -> str:
    """The colleague's messages in the note's DM after the note, oldest first, joined.
    Read with the ASKER's token only when they ask to save it; never stored unless
    they then suggest it."""
    channel = dm.partition(":")[2]
    messages = [
        m for m in messages_after(token, channel, after)
        if m.get("user") == friend_slack and m.get("subtype") in _REPLY_SUBTYPES and not m.get("bot_id")
    ]
    messages.sort(key=lambda m: float(m.get("ts") or 0))
    text = "\n\n".join(str(m.get("text") or "").strip() for m in messages[:MAX_REPLY_MESSAGES])
    return text.strip()[:MAX_ANSWER_CHARS]


def prepare(session: SessionClaims, body: dict) -> dict:
    """What fills the asker's box: the Slack reply as written, or nothing (email:
    they paste it). A failed read is an empty box, never an error."""
    record, turn = _record(session, body)
    text = ""
    mine = slack_link.user_token(session.org_id, session.user_id)
    if record.get("replied_at") and record.get("dm") and record.get("to_slack") and mine:
        try:
            text = colleague_reply(mine[0], record["dm"], record["to_slack"], str(record.get("after") or 0))
        except ProviderError:
            logger.warning("askfriend: could not read the colleague's reply", exc_info=True)
    return {"text": text, "question": turn.question, "to_name": record.get("to_name") or ""}


def _embedding(question: str) -> list[float] | None:
    from ..embeddings import build_embedding_provider

    try:
        return build_embedding_provider().embed([question])[0]
    except Exception:  # noqa: BLE001 - a missed hint, never a failed suggestion
        logger.warning("askfriend: could not embed the question", exc_info=True)
        return None


def _similar(org_id: str, workspace_id: str | None, vector) -> str | None:
    """An approved answer in this scope whose QUESTION is this close (the reuse
    threshold): the approver is told, and may replace it."""
    from ..config.settings import ReuseSettings

    if vector is None:
        return None
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id::text, 1 - (question_embedding <=> %s) FROM ask_friend_answers "
            "WHERE org_id = %s AND workspace_id IS NOT DISTINCT FROM %s::uuid AND status = 'approved' "
            "AND question_embedding IS NOT NULL ORDER BY question_embedding <=> %s LIMIT 1",
            (vector, org_id, workspace_id, vector),
        ).fetchone()
    return row[0] if row and row[1] >= ReuseSettings.from_env().threshold else None


def suggest(session: SessionClaims, body: dict) -> dict:
    record, turn = _record(session, body)
    text = body.get("answer").strip() if isinstance(body.get("answer"), str) else ""
    if not text or len(text) > MAX_ANSWER_CHARS:
        raise HTTPException(status_code=422, detail="answer_invalid")
    workspace_id = body.get("workspace_id") or None
    limit_ask_friend(session.user_id)
    from ..vectorstore.pgvector_store import _to_db_vector

    raw = _embedding(turn.question)
    vector = _to_db_vector(raw) if raw is not None else None
    created = _rows(
        "INSERT INTO ask_friend_answers AS a (org_id, workspace_id, conversation_id, turn_index, asker_id, "
        "friend_id, friend_name, question, answer, friend_slack, similar_to, question_embedding) "
        "SELECT %s, %s, %s, %s, %s, u.id, %s, %s, %s, %s, %s::uuid, %s FROM users u "
        "WHERE u.id = %s::uuid AND u.org_id = %s "
        f"ON CONFLICT (conversation_id, turn_index) DO NOTHING RETURNING {_COLS}",
        (session.org_id, workspace_id, str(body["conversation_id"]), turn.turn_index, session.user_id,
         record.get("to_name") or "Your colleague", turn.question, text, record.get("to_slack"),
         _similar(session.org_id, workspace_id, vector), vector, record["to_user_id"], session.org_id),
    )
    if not created:
        raise HTTPException(status_code=409, detail="already_suggested")
    answer = created[0]
    set_ask_friend_status(conversation_id=answer.conversation_id, org_id=session.org_id,
                          user_id=session.user_id, turn_index=answer.turn_index,
                          status=record["status"], answer_id=answer.id)
    _ask_on_slack(answer, _name(session.org_id, session.user_id))
    return {"answer": {"id": answer.id, "status": answer.status}}


# -- 2. the colleague agrees ---------------------------------------------------------------

def _name(org_id: str, user_id: str) -> str:
    with get_connection() as conn:
        row = conn.execute("SELECT COALESCE(NULLIF(trim(display_name), ''), email) FROM users "
                           "WHERE id = %s::uuid AND org_id = %s", (user_id, org_id)).fetchone()
    return row[0] if row else "A colleague"


def _bot_token(org_id: str, workspace_id: str | None) -> str | None:
    for scope in ([workspace_id, None] if workspace_id else [None]):
        try:
            return get_live_connection_token(org_id, "slack", workspace_id=scope)
        except ProviderError:
            continue
    return None


def _ask_on_slack(answer: Answer, asker_name: str) -> None:
    """The bot DMs the colleague Share / Don't share. Best effort: the bell and
    ``/answers/<id>`` always work, so a failure here is only logged."""
    try:
        token = _bot_token(answer.org_id, answer.workspace_id)
        if token is None:
            return
        slack_id = answer.friend_slack
        if not slack_id:
            with get_connection() as conn:
                row = conn.execute("SELECT email FROM users WHERE id = %s::uuid", (answer.friend_id,)).fetchone()
            slack_id = lookup_user_id(token, row[0]) if row else None
            if not slack_id:
                return
            _rows("UPDATE ask_friend_answers a SET friend_slack = %s WHERE a.id = %s::uuid "
                  f"RETURNING {_COLS}", (slack_id, answer.id))
        channel = open_dm(token, slack_id)
        if channel:
            post_blocks(token, channel, f"{asker_name} wants to add your answer to Handbook",
                        share_blocks(answer, asker_name))
    except Exception:  # noqa: BLE001 - the web path still works
        logger.warning("askfriend: could not ask the colleague on Slack", exc_info=True)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" for line in _escape(text).splitlines() or [""])


def share_blocks(answer: Answer, asker_name: str) -> list[dict]:
    """The bot's ask: the question, the colleague's answer as it would be saved, two buttons."""
    intro = (f"*{_escape(asker_name)}* asked Handbook “{_escape(answer.question)}” and you answered. "
             "They'd like to save your answer so Handbook can answer the next person who asks. "
             "An admin reviews it before anyone sees it.")
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": intro}},
        {"type": "section", "text": {"type": "mrkdwn", "text": _quote(answer.answer)[:2900]}},
        {"type": "actions", "elements": [
            {"type": "button", "action_id": SHARE, "style": "primary", "value": answer.id,
             "text": {"type": "plain_text", "text": "Share"}},
            {"type": "button", "action_id": DECLINE, "value": answer.id,
             "text": {"type": "plain_text", "text": "Don't share"}},
        ]},
    ]


def friend_view(session: SessionClaims, answer_id: str) -> dict:
    """``/answers/<id>``: the colleague (to decide) or the asker (to see where it is)."""
    answer = get(session.org_id, answer_id)
    if answer is None or session.user_id not in (answer.friend_id, answer.asker_id):
        raise HTTPException(status_code=404, detail="not_found")
    status = answer.status
    if status == "awaiting_friend" and answer.created_at < _cutoff():
        status = "expired"
    return {"id": answer.id, "question": answer.question, "answer": answer.answer, "status": status,
            "asker_name": _name(session.org_id, answer.asker_id), "friend_name": answer.friend_name,
            "mine_to_decide": session.user_id == answer.friend_id and status == "awaiting_friend"}


def _cutoff() -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=FRIEND_DAYS)


def friend_decides(org_id: str, answer_id: str, share: bool, *, user_id: str | None = None,
                   slack_user: str | None = None) -> Answer | None:
    """The colleague's Share / Don't share, from the web (``user_id`` = the session's)
    or Slack (``slack_user`` = the clicker, from a Slack-signed payload). Only the
    colleague the note went to, only while the ask is live."""
    if user_id:
        who, value = "a.friend_id = %s::uuid", user_id
    elif slack_user:
        who, value = "a.friend_slack = %s", slack_user
    else:
        return None
    return _move(org_id, answer_id, "awaiting_friend", "awaiting_review" if share else "declined",
                 where=f"AND {who} AND {_LIVE_ASK}", params=(value,))


def friend_web(session: SessionClaims, answer_id: str, body: dict) -> dict:
    if not isinstance(body.get("share"), bool):
        raise HTTPException(status_code=422, detail="share must be true or false")
    moved = friend_decides(session.org_id, answer_id, body["share"], user_id=session.user_id)
    if moved is None:
        raise HTTPException(status_code=409, detail="not_open")
    return {"status": moved.status}


def waiting_on_me(org_id: str, user_id: str) -> list[dict]:
    """The colleague's bell: asks still waiting for their answer."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT a.id::text, a.question, COALESCE(NULLIF(trim(u.display_name), ''), u.email) "
            "FROM ask_friend_answers a JOIN users u ON u.id = a.asker_id "
            f"WHERE a.org_id = %s AND a.friend_id = %s::uuid AND a.status = 'awaiting_friend' AND {_LIVE_ASK} "
            "ORDER BY a.created_at DESC LIMIT 20",
            (org_id, user_id),
        ).fetchall()
    return [{"id": r[0], "question": r[1], "asker_name": r[2]} for r in rows]


# -- 3. the admin or the space's owner approves -------------------------------------------

def _in_scope(org_id: str, workspace_id: str | None, answer_id: str) -> Answer:
    answer = get(org_id, answer_id)
    if answer is None or answer.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="not_found")
    return answer


def review_list(org_id: str, workspace_id: str | None) -> list[dict]:
    """Waiting for review first, then what is live (to remove)."""
    rows = _rows(
        f"SELECT {_COLS} FROM ask_friend_answers a WHERE a.org_id = %s "
        "AND a.workspace_id IS NOT DISTINCT FROM %s::uuid AND a.status IN ('awaiting_review', 'approved') "
        "ORDER BY a.status = 'approved', a.updated_at DESC LIMIT 200",
        (org_id, workspace_id),
    )
    titles = {a.id: a.question for a in rows if a.status == "approved"}
    return [{
        "id": a.id, "question": a.question, "answer": a.answer, "status": a.status,
        "friend_name": a.friend_name, "edited": a.edited, "updated_at": a.updated_at.isoformat(),
        "similar": ({"id": a.similar_to, "question": titles[a.similar_to]}
                    if a.status == "awaiting_review" and a.similar_to in titles else None),
    } for a in rows]


def review_count(org_id: str, workspace_id: str | None) -> int:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT count(*) FROM ask_friend_answers WHERE org_id = %s "
            "AND workspace_id IS NOT DISTINCT FROM %s::uuid AND status = 'awaiting_review'",
            (org_id, workspace_id),
        ).fetchone()
    return int(row[0]) if row else 0


def document_for(answer: Answer):
    """What is indexed: the question, the colleague's words, who and when."""
    from ..sources.base import SourceDocument

    when = f"{answer.updated_at.day} {answer.updated_at:%b %Y}"
    note = " (edited by an admin)" if answer.edited else ""
    return SourceDocument(
        external_id=answer.id,
        title=answer.question,
        content=f"Question: {answer.question}\n\nAnswer: {answer.answer}\n\n"
                f"Answered by {answer.friend_name} through Ask a friend, {when}{note}.",
        last_modified=answer.updated_at,
        last_editor=answer.friend_name,
    )


def _unindex(answer: Answer) -> None:
    from ..vectorstore import build_vector_store

    build_vector_store().delete_source_documents(answer.org_id, PROVIDER, [answer.id],
                                                 workspace_id=answer.workspace_id)


def approve(session: SessionClaims, workspace_id: str | None, answer_id: str, body: dict) -> dict:
    current = _in_scope(session.org_id, workspace_id, answer_id)
    text = body.get("answer")
    if text is not None:
        text = text.strip() if isinstance(text, str) else ""
        if not text or len(text) > MAX_ANSWER_CHARS:
            raise HTTPException(status_code=422, detail="answer_invalid")
    edited = text is not None and text != current.answer
    approved = _move(session.org_id, answer_id, "awaiting_review", "approved",
                     answer=text if edited else None, edited=edited, decided_by=session.user_id)
    if approved is None:
        raise HTTPException(status_code=409, detail="not_open")
    from ..ingestion.pipeline import index_document

    try:
        index_document(document_for(approved), session.org_id, provider=PROVIDER,
                       workspace_id=workspace_id)
    except Exception as exc:  # noqa: BLE001 - back to the queue, nothing half-done
        _move(session.org_id, answer_id, "approved", "awaiting_review")
        raise HTTPException(status_code=502, detail="index_failed") from exc
    replaced = body.get("replace") is True and approved.similar_to
    if replaced:
        _remove(session, workspace_id, approved.similar_to)
    return {"status": "approved", "replaced": bool(replaced)}


def reject(session: SessionClaims, workspace_id: str | None, answer_id: str) -> dict:
    _in_scope(session.org_id, workspace_id, answer_id)
    if _move(session.org_id, answer_id, "awaiting_review", "rejected", decided_by=session.user_id) is None:
        raise HTTPException(status_code=409, detail="not_open")
    return {"status": "rejected"}


def _remove(session: SessionClaims, workspace_id: str | None, answer_id: str) -> Answer | None:
    removed = _move(session.org_id, answer_id, "approved", "removed", decided_by=session.user_id,
                    where="AND a.workspace_id IS NOT DISTINCT FROM %s::uuid", params=(workspace_id,))
    if removed is not None:
        _unindex(removed)
    return removed


def remove(session: SessionClaims, workspace_id: str | None, answer_id: str) -> dict:
    _in_scope(session.org_id, workspace_id, answer_id)
    if _remove(session, workspace_id, answer_id) is None:
        raise HTTPException(status_code=409, detail="not_open")
    return {"status": "removed"}
