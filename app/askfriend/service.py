"""Ask a friend, end to end: who may receive, whether the asker must tick, the
draft the asker checks, delivery (Slack as the asker, or email), and the
one-recipient record that a Slack reply later completes.

Everything identifying comes from the session and the DB: the conversation must
be the asker's, the turn must be one that offered Ask a friend, and the
recipient must be a member of the chat's scope. Refusals are HTTP errors with a
short code the web app reads.
"""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import HTTPException

from ..auth.session import SessionClaims
from ..core.exceptions import AuthError
from ..db import get_connection
from ..memory.conversations import (
    ConversationTurnRow, claim_ask_friend, get_conversation_turns, mark_ask_friend_seen,
    release_ask_friend, set_ask_friend_status, unseen_ask_friend_replies,
)
from ..security.rate_limit import limit_ask_friend, limit_email, limit_question
from ..sources.slack_utils import lookup_user_id
from ..workspaces import assert_member
from . import slack_link
from .deliver import (
    DeliveryUnknown, company_slack, email_html, email_text, send_email, send_slack, slack_text,
)
from .privacy import needs_approval
from .summary import summarize

#: The note the asker checked and may have edited; longer is refused, never cut.
MAX_NOTE_CHARS = 4000


def scope_people(org_id: str, workspace_id: str | None) -> list[dict]:
    """Everyone in the chat's scope: the space's members, or the whole company.
    ``name`` is the display name they chose, else their email (never a guess)."""
    with get_connection() as conn:
        if workspace_id:
            rows = conn.execute(
                "SELECT u.id::text, u.email, u.display_name FROM workspace_members wm "
                "JOIN users u ON u.id = wm.user_id JOIN workspaces w ON w.id = wm.workspace_id "
                "WHERE wm.workspace_id = %s AND w.org_id = %s",
                (workspace_id, org_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id::text, email, display_name FROM users WHERE org_id = %s", (org_id,)
            ).fetchall()
    people = [{"user_id": r[0], "email": r[1], "name": (r[2] or "").strip() or r[1]} for r in rows]
    return sorted(people, key=lambda p: p["name"].lower())


def _scope(session: SessionClaims, workspace_id: str | None) -> None:
    if workspace_id:
        try:
            assert_member(workspace_id, session.org_id, session.user_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail="not_a_member") from exc


def people(session: SessionClaims, workspace_id: str | None) -> list[dict]:
    _scope(session, workspace_id)
    return [p for p in scope_people(session.org_id, workspace_id) if p["user_id"] != session.user_id]


def _context(session: SessionClaims, body: dict) -> tuple[list[ConversationTurnRow], dict, dict]:
    """(turns up to the refused one, recipient, asker), or the HTTP refusal."""
    workspace_id = body.get("workspace_id") or None
    _scope(session, workspace_id)
    turns = get_conversation_turns(
        conversation_id=str(body.get("conversation_id") or ""), org_id=session.org_id,
        user_id=session.user_id, workspace_id=workspace_id,
    ) if body.get("conversation_id") else []
    question = body.get("question")
    wanted = body.get("turn_index")
    if isinstance(wanted, int) and not isinstance(wanted, bool):
        # The bubble clicked: Deep analysis re-asks the same question, so the text alone is ambiguous.
        at = next((i for i, t in enumerate(turns) if t.turn_index == wanted), None)
    else:
        at = next((i for i in range(len(turns) - 1, -1, -1) if turns[i].question == question), None)
    if at is None or not (turns[at].meta or {}).get("ask_friend"):
        raise HTTPException(status_code=404, detail="not_found")
    everyone = {p["user_id"]: p for p in scope_people(session.org_id, workspace_id)}
    recipient = everyone.get(str(body.get("recipient_user_id") or ""))
    asker = everyone.get(session.user_id)
    if recipient is None or asker is None or recipient["user_id"] == session.user_id:
        raise HTTPException(status_code=403, detail="not_in_scope")
    return turns[: at + 1], recipient, asker


def _slack(session: SessionClaims, body: dict, recipient: dict) -> tuple[str, tuple | None]:
    """Whether this note can go by Slack as the asker: ``("ready", (token, team, me))``;
    ``"connect"`` (they have not signed in to Slack yet); ``"absent"`` (the colleague
    is not in that Slack); ``"off"`` (this chat's scope has no Slack)."""
    if not company_slack(session.org_id, body.get("workspace_id") or None):
        return "off", None
    mine = slack_link.user_token(session.org_id, session.user_id)
    if mine is None:
        return "connect", None
    return ("ready", mine) if lookup_user_id(mine[0], recipient["email"]) else ("absent", None)


def check(session: SessionClaims, body: dict) -> dict:
    turns, recipient, _ = _context(session, body)
    return {
        "needs_approval": needs_approval(session.org_id, turns, recipient["email"]),
        "slack": _slack(session, body, recipient)[0],
    }


def _open_to_send(turns: list[ConversationTurnRow], body: dict) -> dict | None:
    """The earlier record, after refusing a second send: once sent, never again;
    after an UNKNOWN outcome, only when the asker says so."""
    earlier = (turns[-1].meta or {}).get("ask_friend_sent")
    if earlier and not (body.get("confirm_resend") is True and earlier.get("status") == "unknown"):
        raise HTTPException(status_code=409, detail="already_sent")
    return earlier


def _summary(turns: list[ConversationTurnRow], question: str, model: str | None,
             session: SessionClaims, asker_name: str = "The person") -> str:
    """The asker's picked model writes it, charged to them like any question."""
    from ..llm import build_llm_provider
    from ..llm.routed import use_model
    from ..security.ai_spend import charge_to

    use_model(model, org_id=session.org_id)
    charge_to(session.user_id, session.org_id)
    return summarize(turns, question, build_llm_provider(), asker_name=asker_name)


def draft(session: SessionClaims, body: dict) -> dict:
    """The note the asker checks before it goes (sent as them, so they see it first).
    The asker's picked model writes it, charged like any question."""
    turns, _, asker = _context(session, body)
    _open_to_send(turns, body)
    model = body.get("model") if isinstance(body.get("model"), str) else None
    limit_question(session, model)
    try:
        note = _summary(turns, turns[-1].question, model, session, asker["name"])
    except Exception as exc:  # noqa: BLE001 - the asker can try again
        raise HTTPException(status_code=502, detail="draft_failed") from exc
    return {"note": note, "question": turns[-1].question}


def _answer_link(conversation_id: str, turn_index: int) -> str | None:
    """The email's "Answer in Handbook" page; none without a known web address."""
    from ..config.settings import ApiSettings

    base = (ApiSettings.from_env().frontend_url or "").rstrip("/")
    return f"{base}/reply/{conversation_id}/{turn_index}" if base else None


def send(session: SessionClaims, body: dict) -> dict:
    turns, recipient, asker = _context(session, body)
    question = turns[-1].question
    earlier = _open_to_send(turns, body)
    via = body.get("via")
    if via not in ("slack", "email"):
        raise HTTPException(status_code=422, detail="via must be slack or email")
    note = body.get("note").strip() if isinstance(body.get("note"), str) else ""
    if not note or len(note) > MAX_NOTE_CHARS:
        raise HTTPException(status_code=422, detail="note_invalid")
    if needs_approval(session.org_id, turns, recipient["email"]) and body.get("approve_private") is not True:
        raise HTTPException(status_code=409, detail="approval_required")
    mine = None
    if via == "slack":
        state, mine = _slack(session, body, recipient)
        if state != "ready":
            raise HTTPException(status_code=409, detail=f"slack_{state}")
    limit_ask_friend(session.user_id)
    if via == "email":
        limit_email(f"user:{session.user_id}")

    sent_at = datetime.now(timezone.utc)
    entry = {"to_name": recipient["name"], "to_user_id": recipient["user_id"], "via": via,
             "status": "sending", "at": sent_at.isoformat(timespec="seconds")}
    claim = dict(conversation_id=str(body["conversation_id"]), org_id=session.org_id,
                 user_id=session.user_id, turn_index=turns[-1].turn_index)
    if not claim_ask_friend(**claim, entry=entry, replace_unknown=bool(earlier)):
        raise HTTPException(status_code=409, detail="already_sent")
    # The record stays only once the note went out (sent) or may have (unknown).
    outcome, where = None, {}
    try:
        if via == "slack":
            token, team, _me = mine
            landed = send_slack(token, recipient["email"], slack_text(note, question),
                                key=f"{claim['conversation_id']}:{claim['turn_index']}")
            # Where the reply will appear: this DM, from this person, after this message.
            where = {"dm": f"{team}:{landed.channel}", "to_slack": landed.recipient,
                     "after": landed.ts or f"{sent_at.timestamp():.6f}"}
        else:
            link = _answer_link(claim["conversation_id"], claim["turn_index"])
            send_email(recipient["email"], asker["email"], asker["name"],
                       email_text(asker["name"], note, question, link),
                       email_html(asker["name"], note, question, link) if link else None)
        outcome = "sent"
    except DeliveryUnknown:
        outcome = "unknown"  # may have arrived: never retried by us, the asker is told
    except Exception as exc:  # noqa: BLE001 - any other failure: nothing was sent, say so
        raise HTTPException(status_code=502, detail="delivery_failed") from exc
    finally:
        if outcome is None:
            release_ask_friend(**claim)  # the asker may try again
        else:
            set_ask_friend_status(**claim, status=outcome, **where)
    return {"sent": {**entry, "status": outcome}}


def seen(session: SessionClaims, body: dict) -> dict:
    """The asker opened a colleague's reply: it leaves the bell."""
    turn = body.get("turn_index")
    if not isinstance(turn, int) or isinstance(turn, bool) or not body.get("conversation_id"):
        raise HTTPException(status_code=422, detail="conversation_id and turn_index are required")
    mark_ask_friend_seen(conversation_id=str(body["conversation_id"]), org_id=session.org_id,
                         user_id=session.user_id, turn_index=turn)
    return {"ok": True}


def reply_items(org_id: str, user_id: str) -> list[dict]:
    """The bell's "X replied to your question" lines: the asker's own notes only."""
    items = []
    for r in unseen_ask_friend_replies(org_id, user_id):
        question = r.get("question") or ""
        items.append({
            "kind": "reply", "severity": "medium", "provider": "slack" if r.get("via") == "slack" else "",
            "scope": "Ask a friend",
            "title": f"{r.get('to_name') or 'Your colleague'} "
                     f"{'answered' if r.get('reply_text') else 'replied to'} your question",
            "detail": question if len(question) <= 140 else question[:139] + "\u2026",
            # The reply itself when Slack gave a link, else the chat it came from.
            "action": "View in Slack" if r.get("reply_link") else "Open the chat",
            "href": r.get("reply_link") or f"/chat?c={quote(r['conversation_id'])}",
            "ref": {"conversation_id": r["conversation_id"], "turn_index": r["turn_index"]},
        })
    return items
