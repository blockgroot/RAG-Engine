"""Ask a friend routes: who can receive, whether the asker must tick, the draft
they check, send, a reply opened, and the asker's own Slack sign-in.

Thin: identity comes from the session (``deps.get_session``); the rules live in
``app.askfriend.service``.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import RedirectResponse

from ..askfriend import service, slack_link
from ..auth.session import SessionClaims
from ..core.exceptions import ProviderError
from .deps import get_session

router = APIRouter(tags=["ask-friend"])


@router.get("/ask-friend/people")
def ask_friend_people(workspace_id: str | None = None,
                      session: SessionClaims = Depends(get_session)) -> dict:
    return {"people": service.people(session, workspace_id)}


@router.post("/ask-friend/check")
def ask_friend_check(body: dict = Body(...), session: SessionClaims = Depends(get_session)) -> dict:
    return service.check(session, body)


@router.post("/ask-friend/draft")
def ask_friend_draft(body: dict = Body(...), session: SessionClaims = Depends(get_session)) -> dict:
    return service.draft(session, body)


@router.post("/ask-friend/send")
def ask_friend_send(body: dict = Body(...), session: SessionClaims = Depends(get_session)) -> dict:
    return service.send(session, body)


@router.post("/ask-friend/seen")
def ask_friend_seen(body: dict = Body(...), session: SessionClaims = Depends(get_session)) -> dict:
    return service.seen(session, body)


@router.get("/ask-friend/replies")
def ask_friend_replies(session: SessionClaims = Depends(get_session)) -> dict:
    """The bell's reply lines alone: polled each minute, so it stays one indexed
    query and never re-runs the rest of the bell (topic grouping)."""
    return {"items": service.reply_items(session.org_id, session.user_id)}


@router.get("/ask-friend/slack")
def ask_friend_slack(session: SessionClaims = Depends(get_session)) -> dict:
    """Whether this person signed in to Slack for Ask a friend (Account page)."""
    return {"connected": slack_link.user_token(session.org_id, session.user_id) is not None}


@router.get("/ask-friend/slack/connect")
def ask_friend_slack_connect(session: SessionClaims = Depends(get_session)):
    try:
        return RedirectResponse(url=slack_link.connect_url(session.org_id, session.user_id))
    except ProviderError as exc:  # no Slack app, or its stored secret can't be read
        raise HTTPException(status_code=409, detail="slack_app_missing") from exc


@router.delete("/ask-friend/slack")
def ask_friend_slack_disconnect(session: SessionClaims = Depends(get_session)) -> dict:
    return {"deleted": slack_link.disconnect(session.org_id, session.user_id)}
