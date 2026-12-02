"""A colleague's Ask a friend answer, saved for everyone in the chat's scope.

Nothing is indexed without two yeses. The moment the colleague replies on Slack
they are offered Share / Don't share (``offer_from_reply``), with only the messages
that answer the question (``reply_pick``); for an email note the asker pastes it
(email replies are not seen). The colleague agrees
(their reply was a private DM), and the admin (company chat) or the space's owner
(space chat) approves it. Only then is it indexed, as one ``handbook`` document that every
tool's search admits beside its own (``vectorstore`` pins). Each step is one
conditional UPDATE on ``ask_friend_answers``, so people act days apart and a
double click never indexes twice. Files in the reply go the same way
(``answer_files``): named until Share, read for the approver, indexed with the
answer. Declined, rejected and removed rows lose their text and files at once.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from ..auth.credentials import get_live_connection_token
from ..auth.session import SessionClaims
from ..core.exceptions import ProviderError, SourceError
from ..db import get_connection
from ..memory.conversations import get_conversation_turns, set_ask_friend_status
from ..security.rate_limit import limit_ask_friend
from ..sources.slack_utils import (
    lookup_user_id, messages_after, open_dm, post_blocks, post_message, thread_messages,
)
from . import answer_files, reply_pick, slack_link
from .replies import _REPLY_SUBTYPES

logger = logging.getLogger(__name__)

#: ``documents.source_provider`` of an approved answer.
PROVIDER = "handbook"
#: The colleague's say lapses after this long; the suggestion is then dead.
FRIEND_DAYS = 14
MAX_ANSWER_CHARS = 4000
#: The colleague's messages read from the DM to fill the box (one page, bounded).
MAX_REPLY_MESSAGES = 20
#: Threads read besides the DM itself: the note's, and ones under later messages.
MAX_REPLY_THREADS = 5

#: Slack buttons on the bot's ask to the colleague (``api.slack_act`` routes them here).
SHARE, DECLINE = "afa_share", "afa_decline"

_COLS = ("a.id::text, a.org_id::text, a.workspace_id::text, a.conversation_id::text, a.turn_index, "
         "a.asker_id::text, a.friend_id::text, a.friend_name, a.question, a.answer, a.status, "
         "a.friend_slack, a.similar_to::text, a.edited, a.created_at, a.updated_at, a.from_reply, a.files")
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
    from_reply: bool = False
    #: The reply's files: ``{id, name, url, size}`` until read, then ``text`` or ``error``.
    files: list | None = None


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
    """``frm`` → ``to``, only if it is still ``frm``. Text and files go when it ends unshared."""
    if not _is_id(answer_id):
        return None
    text = "''" if to in ("declined", "rejected", "removed") else ("%s" if answer is not None else "a.answer")
    files = "NULL" if to in ("declined", "rejected", "removed") else "a.files"
    sql = (f"UPDATE ask_friend_answers a SET status = %s, answer = {text}, files = {files}, "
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


def colleague_reply(token: str, dm: str, friend_slack: str, after: str, question: str) -> str:
    """The colleague's reply as text (see ``reply_parts``)."""
    return reply_parts(token, dm, friend_slack, after, question)[0]


def reply_parts(token: str, dm: str, friend_slack: str, after: str,
                question: str) -> tuple[str, list[dict]]:
    """The colleague's messages after the note (DM and threads, oldest first) that
    answer ``question``: their text joined, and their files. Read with the ASKER's
    token; stored only as an offer or a suggestion."""
    channel = dm.partition(":")[2]
    found = {m.get("ts"): m for m in messages_after(token, channel, after)}
    threads = [after] + [ts for ts, m in found.items() if m.get("reply_count")]
    for thread_ts in threads[:MAX_REPLY_THREADS]:
        try:
            found.update({m.get("ts"): m for m in thread_messages(token, channel, str(thread_ts))})
        except SourceError:
            continue  # the note's own time was a fallback, or the thread is gone
    messages = [
        m for m in found.values()
        if m.get("user") == friend_slack and m.get("subtype") in _REPLY_SUBTYPES and not m.get("bot_id")
        and float(m.get("ts") or 0) > float(after or 0)
    ]
    messages.sort(key=lambda m: float(m.get("ts") or 0))
    messages = reply_pick.answering(question, messages[:MAX_REPLY_MESSAGES])
    text = "\n\n".join(t for t in (str(m.get("text") or "").strip() for m in messages) if t)
    return text.strip()[:MAX_ANSWER_CHARS], answer_files.refs_from(messages)


def prepare(session: SessionClaims, body: dict) -> dict:
    """What fills the asker's box: the Slack reply as written, or nothing (email:
    they paste it). A failed read is an empty box, never an error."""
    record, turn = _record(session, body)
    text, files = _read_reply(session.org_id, session.user_id, record, turn.question)
    return {"text": text, "question": turn.question, "to_name": record.get("to_name") or "",
            "files": [f["name"] for f in files]}


def _read_reply(org_id: str, asker_id: str, record: dict, question: str) -> tuple[str, list[dict]]:
    """The Slack reply (text, file refs) with the asker's token; empty on any doubt.
    Not only once a reply was noticed: one sent before the app could see DMs is still there."""
    mine = slack_link.user_token(org_id, asker_id)
    if not (record.get("dm") and record.get("to_slack") and mine):
        return "", []
    try:
        return reply_parts(mine[0], record["dm"], record["to_slack"], str(record.get("after") or 0),
                           question)
    except ProviderError:
        logger.warning("askfriend: could not read the colleague's reply", exc_info=True)
        return "", []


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


def _create(org_id: str, workspace_id: str | None, conversation_id: str, turn_index: int,
            asker_id: str, record: dict, question: str, text: str, *, from_reply: bool,
            files: list[dict] | None = None, shared: bool = False) -> Answer | None:
    """One suggestion per turn (None when the turn already has one); the turn
    remembers it. The colleague is asked on Slack, unless they ``shared`` it
    themselves (their answer page): then it waits for review and reviewers are told."""
    from ..vectorstore.pgvector_store import _to_db_vector

    raw = _embedding(question)
    vector = _to_db_vector(raw) if raw is not None else None
    created = _rows(
        "INSERT INTO ask_friend_answers AS a (org_id, workspace_id, conversation_id, turn_index, asker_id, "
        "friend_id, friend_name, question, answer, friend_slack, similar_to, question_embedding, from_reply, "
        "files, status) SELECT %s, %s, %s, %s, %s, u.id, %s, %s, %s, %s, %s::uuid, %s, %s, %s::jsonb, %s "
        "FROM users u "
        "WHERE u.id = %s::uuid AND u.org_id = %s "
        f"ON CONFLICT (conversation_id, turn_index) DO NOTHING RETURNING {_COLS}",
        (org_id, workspace_id, conversation_id, turn_index, asker_id,
         record.get("to_name") or "Your colleague", question, text, record.get("to_slack"),
         _similar(org_id, workspace_id, vector), vector, from_reply, json.dumps(files) if files else None,
         "awaiting_review" if shared else "awaiting_friend", record["to_user_id"], org_id),
    )
    if not created:
        return None
    answer = created[0]
    set_ask_friend_status(conversation_id=conversation_id, org_id=org_id, user_id=asker_id,
                          turn_index=turn_index, status=record.get("status") or "sent", answer_id=answer.id)
    if shared:
        _tell_reviewers(answer)
    else:
        _ask_on_slack(answer, _name(org_id, asker_id))
    return answer


def suggest(session: SessionClaims, body: dict) -> dict:
    record, turn = _record(session, body)
    text = body.get("answer").strip() if isinstance(body.get("answer"), str) else ""
    if not text or len(text) > MAX_ANSWER_CHARS:
        raise HTTPException(status_code=422, detail="answer_invalid")
    limit_ask_friend(session.user_id)
    _, files = _read_reply(session.org_id, session.user_id, record, turn.question)   # from Slack, not the client
    answer = _create(session.org_id, body.get("workspace_id") or None, str(body["conversation_id"]),
                     turn.turn_index, session.user_id, record, turn.question, text, from_reply=False,
                     files=files)
    if answer is None:
        raise HTTPException(status_code=409, detail="already_suggested")
    return {"answer": {"id": answer.id, "status": answer.status}}


def _turn(org_id: str, conversation_id: str, turn_index: int) -> tuple[str, str | None, dict] | None:
    """(question, the chat's space, its Ask a friend record) for a background caller."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT t.question, c.workspace_id::text, t.meta->'ask_friend_sent' FROM conversation_turns t "
            "JOIN conversations c ON c.id = t.conversation_id WHERE t.conversation_id = %s::uuid "
            "AND t.org_id = %s AND t.turn_index = %s", (conversation_id, org_id, turn_index),
        ).fetchone()
    return (row[0], row[1], row[2] or {}) if row else None


def offer_from_reply(org_id: str, conversation_id: str, asker_id: str, turn_index: int, token: str) -> None:
    """A colleague's message on Slack: once their messages answer the question, offer
    them Share / Don't share with those messages (the asker's token, as for the
    permalink). Called for each message until an offer exists, so "Cool" first and
    the answer later still works. Held only until they decide (``FRIEND_DAYS``).
    Never raises."""
    try:
        found = _turn(org_id, conversation_id, turn_index)
        if found is None:
            return
        question, workspace_id, record = found
        if record.get("answer_id") or not (record.get("dm") and record.get("to_slack")
                                           and record.get("to_user_id")):
            return
        text, files = reply_parts(token, record["dm"], record["to_slack"], str(record.get("after") or 0),
                                  question)
        if text or files:   # a file alone is an answer too; nothing answering = no offer
            _create(org_id, workspace_id, conversation_id, turn_index, asker_id, record, question, text,
                    from_reply=True, files=files)
    except Exception:  # noqa: BLE001 - runs after Slack was acked; the asker can still suggest it
        logger.warning("askfriend: could not offer the colleague to share", exc_info=True)


def _refresh(answer: Answer) -> None:
    """The colleague pressed Share. An offered answer re-reads the reply first, so lines
    and files added after the offer are what they share (the stored text stands on
    any doubt). Then every file is read, so the approver reviews what would be indexed."""
    text, files = answer.answer, list(answer.files or [])
    mine = slack_link.user_token(answer.org_id, answer.asker_id)
    try:
        found = _turn(answer.org_id, answer.conversation_id, answer.turn_index)
        record = found[2] if found else {}
        if answer.from_reply and mine and record.get("dm") and record.get("to_slack"):
            fresh_text, fresh_files = reply_parts(mine[0], record["dm"], record["to_slack"],
                                                  str(record.get("after") or 0), answer.question)
            if fresh_text or fresh_files:
                text, files = fresh_text, fresh_files
    except Exception:  # noqa: BLE001 - what they were shown still stands
        logger.warning("askfriend: could not re-read the reply before sharing", exc_info=True)
    if files:
        files = (answer_files.read(mine[0], files) if mine else
                 [{"id": f.get("id"), "name": f.get("name"),
                   "error": "The asker's Slack is disconnected, so the file couldn't be read."} for f in files])
    _rows("UPDATE ask_friend_answers a SET answer = %s, files = %s::jsonb WHERE a.id = %s::uuid "
          f"AND a.org_id = %s AND a.status = 'awaiting_friend' RETURNING {_COLS}",
          (text, json.dumps(files) if files else None, answer.id, answer.org_id))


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
                row = conn.execute("SELECT email FROM users WHERE id = %s::uuid AND org_id = %s",
                                   (answer.friend_id, answer.org_id)).fetchone()
            slack_id = lookup_user_id(token, row[0]) if row else None
            if not slack_id:
                return
            _rows("UPDATE ask_friend_answers a SET friend_slack = %s WHERE a.id = %s::uuid "
                  f"AND a.org_id = %s RETURNING {_COLS}", (slack_id, answer.id, answer.org_id))
        channel = open_dm(token, slack_id)
        if channel:
            post_blocks(token, channel, f"{asker_name} would like to save your answer in Handbook",
                        share_blocks(answer, asker_name))
    except Exception:  # noqa: BLE001 - the web path still works
        logger.warning("askfriend: could not ask the colleague on Slack", exc_info=True)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" for line in _escape(text).splitlines() or [""])


def audience(org_id: str, workspace_id: str | None) -> str:
    """Who would get the answer: the chat's scope, in words."""
    if not workspace_id:
        return "everyone in the company"
    from ..workspaces.store import get_workspace_name

    name = get_workspace_name(org_id, workspace_id)
    return f"everyone in the {name} space" if name else "everyone in this space"


def share_blocks(answer: Answer, asker_name: str) -> list[dict]:
    """The bot's ask: the question, the colleague's answer as it would be saved, two buttons."""
    reviewer = "the space's owner" if answer.workspace_id else "an admin"
    intro = (f"*{_escape(asker_name)}* asked Handbook “{_escape(answer.question)}” and you answered. "
             f"If you share it, Handbook keeps your answer for {audience(answer.org_id, answer.workspace_id)}, "
             f"so the next person who asks gets it straight away. {reviewer.capitalize()} reviews it first.")
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": intro}}]
    if answer.answer:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": _quote(answer.answer)[:2900]}})
    if answer.files:
        names = ", ".join(_escape(str(f.get("name"))) for f in answer.files)
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text":
                       f"📎 Shared with it, if you press Share: {names[:2800]}"}]})
    return [
        *blocks,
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
            "audience": audience(session.org_id, answer.workspace_id),
            "files": answer_files.for_review(answer.files),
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
    current = get(org_id, answer_id)
    if share and current and current.status == "awaiting_friend" and value in (
            current.friend_id, current.friend_slack):
        _refresh(current)
    moved = _move(org_id, answer_id, "awaiting_friend", "awaiting_review" if share else "declined",
                  where=f"AND {who} AND {_LIVE_ASK}", params=(value,))
    if moved is not None and share:
        _tell_reviewers(moved)
    return moved


#: Reviewers told on Slack at once; the bell tells everyone else within a minute.
MAX_TOLD_REVIEWERS = 5


def _reviewer_emails(answer: Answer) -> list[str]:
    """The company's admins (company chat) or the space's owners (space chat)."""
    with get_connection() as conn:
        if answer.workspace_id:
            rows = conn.execute(
                "SELECT u.email FROM workspace_members m JOIN workspaces w ON w.id = m.workspace_id "
                "JOIN users u ON u.id = m.user_id WHERE w.org_id = %s AND m.workspace_id = %s::uuid "
                "AND m.role = 'owner' AND u.org_id = %s LIMIT %s",
                (answer.org_id, answer.workspace_id, answer.org_id, MAX_TOLD_REVIEWERS)).fetchall()
        else:
            rows = conn.execute("SELECT email FROM users WHERE org_id = %s AND role = 'admin' "
                                "ORDER BY created_at LIMIT %s",
                                (answer.org_id, MAX_TOLD_REVIEWERS)).fetchall()
    return [r[0] for r in rows]


def _tell_reviewers(answer: Answer) -> None:
    """The colleague shared: the bot DMs whoever approves it, with a link to the
    review page. The question only, never the answer (it is not approved yet).
    Best effort: the bell carries the same item."""
    from ..config.settings import ApiSettings

    try:
        token = _bot_token(answer.org_id, answer.workspace_id)
        if token is None:
            return
        base = (ApiSettings.from_env().frontend_url or "").rstrip("/")
        path = f"/workspaces/{answer.workspace_id}/answers" if answer.workspace_id else "/admin/answers"
        text = (f"{answer.friend_name} shared their answer to “{_escape(answer.question)}” for "
                f"{audience(answer.org_id, answer.workspace_id)}. It waits for your review"
                + (f": <{base}{path}|Colleague answers>" if base else " on Colleague answers in Handbook") + ".")
        for email in _reviewer_emails(answer):
            slack_id = lookup_user_id(token, email)
            channel = open_dm(token, slack_id) if slack_id else None
            if channel:
                post_message(token, channel, text)
    except Exception:  # noqa: BLE001 - the bell still tells them
        logger.warning("askfriend: could not tell the reviewers on Slack", exc_info=True)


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
            "SELECT a.id::text, a.question, COALESCE(NULLIF(trim(u.display_name), ''), u.email), "
            "a.workspace_id::text "
            "FROM ask_friend_answers a JOIN users u ON u.id = a.asker_id "
            f"WHERE a.org_id = %s AND a.friend_id = %s::uuid AND a.status = 'awaiting_friend' AND {_LIVE_ASK} "
            "ORDER BY a.created_at DESC LIMIT 20",
            (org_id, user_id),
        ).fetchall()
    return [{"id": r[0], "question": r[1], "asker_name": r[2], "audience": audience(org_id, r[3])}
            for r in rows]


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
        "files": answer_files.for_review(a.files),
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
    """What is indexed: the question, the answer and its files, nothing else. Once
    approved it is the company's answer: no "answered by … through Ask a friend" line,
    and no editor name for the answer to cite (who answered stays on the review page)."""
    from ..sources.base import SourceDocument

    return SourceDocument(
        external_id=answer.id,
        title=answer.question,
        content="\n\n".join(p for p in (
            f"Question: {answer.question}",
            f"Answer: {answer.answer}" if answer.answer else "",
            answer_files.indexed_text(answer.files),
        ) if p),
        last_modified=answer.updated_at,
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
        if len(text) > MAX_ANSWER_CHARS:
            raise HTTPException(status_code=422, detail="answer_invalid")
    keep_files = body.get("files") is not False
    has_file_text = keep_files and bool(answer_files.indexed_text(current.files))
    if not (text if text is not None else current.answer) and not has_file_text:
        raise HTTPException(status_code=422, detail="answer_invalid")   # nothing to index
    edited = text is not None and text != current.answer
    approved = _move(session.org_id, answer_id, "awaiting_review", "approved",
                     answer=text if edited else None, edited=edited, decided_by=session.user_id)
    if approved is None:
        raise HTTPException(status_code=409, detail="not_open")
    from ..ingestion.pipeline import index_document

    try:
        index_document(document_for(approved if keep_files else replace(approved, files=None)),
                       session.org_id, provider=PROVIDER, workspace_id=workspace_id)
    except Exception as exc:  # noqa: BLE001 - back to the queue with its files, nothing half-done
        _move(session.org_id, answer_id, "approved", "awaiting_review")
        raise HTTPException(status_code=502, detail="index_failed") from exc
    if not keep_files and approved.files:   # left out by the approver: dropped once indexed
        _rows("UPDATE ask_friend_answers a SET files = NULL WHERE a.id = %s::uuid "
              f"AND a.org_id = %s RETURNING {_COLS}", (approved.id, session.org_id))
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
