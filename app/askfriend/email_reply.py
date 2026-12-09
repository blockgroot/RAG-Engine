"""The colleague answers an EMAIL note in Handbook (the email's "Answer in Handbook").

Handbook never sees a reply by email (it goes to the asker), so the email links a
page where the colleague, signed in, writes the answer: it reaches the asker's chat
and bell at once, and may go straight to review if the colleague shares it (they
wrote it for that, so their Share is the agreement). No link works without the
sign-in: a forwarded email must not answer, or share, as them.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from ..auth.session import SessionClaims
from ..db import get_connection
from ..memory.conversations import record_ask_friend_reply
from . import answers


def _ask(session: SessionClaims, conversation_id: str, turn_index: int) -> dict:
    """The email note sent to THIS person, still open; else 404 (never says why)."""
    if not answers._is_id(conversation_id):
        raise HTTPException(status_code=404, detail="not_found")
    with get_connection() as conn:
        row = conn.execute(
            "SELECT t.question, c.workspace_id::text, c.user_id::text, t.meta->'ask_friend_sent' "
            "FROM conversation_turns t JOIN conversations c ON c.id = t.conversation_id "
            "WHERE t.conversation_id = %s::uuid AND c.org_id = %s::uuid AND t.turn_index = %s",
            (conversation_id, session.org_id, turn_index),
        ).fetchone()
    record = (row[3] or {}) if row else {}
    try:
        sent_at = datetime.fromisoformat(str(record.get("at")))
    except ValueError:
        sent_at = None
    if (not row or record.get("via") != "email" or record.get("status") != "sent"
            or record.get("to_user_id") != session.user_id or sent_at is None
            or sent_at < datetime.now(timezone.utc) - timedelta(days=answers.FRIEND_DAYS)):
        raise HTTPException(status_code=404, detail="not_found")
    return {"question": row[0], "workspace_id": row[1], "asker_id": row[2], "record": record}


def view(session: SessionClaims, conversation_id: str, turn_index: int) -> dict:
    ask = _ask(session, conversation_id, turn_index)
    record = ask["record"]
    return {
        "question": ask["question"],
        "asker_name": answers._name(session.org_id, ask["asker_id"]),
        "audience": answers.audience(session.org_id, ask["workspace_id"]),
        "answered": "replied_at" in record,
        "answer": record.get("reply_text") or "",
        "shared": bool(record.get("answer_id")),
    }


def answer(session: SessionClaims, conversation_id: str, turn_index: int, body: dict) -> dict:
    """Once per note: the answer reaches the asker; ``share`` also sends it to review."""
    ask = _ask(session, conversation_id, turn_index)
    text = body.get("answer").strip() if isinstance(body.get("answer"), str) else ""
    if not text or len(text) > answers.MAX_ANSWER_CHARS or not isinstance(body.get("share"), bool):
        raise HTTPException(status_code=422, detail="answer_invalid")
    if not record_ask_friend_reply(conversation_id=conversation_id, org_id=session.org_id,
                                   user_id=ask["asker_id"], turn_index=turn_index, link=None, text=text):
        raise HTTPException(status_code=409, detail="already_answered")
    shared = False
    if body["share"]:
        shared = answers._create(session.org_id, ask["workspace_id"], conversation_id, turn_index,
                                 ask["asker_id"], ask["record"], ask["question"], text,
                                 from_reply=True, shared=True) is not None
    return {"answered": True, "shared": shared}
