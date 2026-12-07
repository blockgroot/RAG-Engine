"""Ask a friend routes: who can receive, whether the asker must tick, the draft
they check, send, a reply opened, the asker's own Slack sign-in, an email note's
answer page, and saving the colleague's answer for everyone (suggest, the colleague agrees, the admin or the
space's owner approves).

Thin: identity comes from the session (``deps.get_session``); the rules live in
``app.askfriend.service`` and ``app.askfriend.answers``.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import RedirectResponse

from ..askfriend import answers, email_reply, service, slack_link
from ..auth.session import SessionClaims
from ..core.exceptions import ProviderError
from .deps import get_session, require_admin, require_workspace_owner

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
    """The bell's Ask a friend lines alone (a colleague replied; a colleague asks to
    save your answer; answers waiting for your approval): polled each minute, so
    they stay a few indexed queries and never re-run the rest of the bell (topic
    grouping)."""
    from ..workspaces.store import list_my_workspaces
    from .notifications import _review_items, _share_items

    items = service.reply_items(session.org_id, session.user_id) + _share_items(
        session.org_id, session.user_id)
    if session.role == "admin":
        items += _review_items(session.org_id, None, "Company", "/admin/answers")
    for space in list_my_workspaces(session.org_id, session.user_id):
        if space.role == "owner":
            items += _review_items(session.org_id, space.id, space.name,
                                   f"/workspaces/{space.id}/answers")
    return {"items": items}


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


# -- Saving the colleague's answer for everyone -------------------------------------


@router.post("/ask-friend/answer/prepare")
def ask_friend_answer_prepare(body: dict = Body(...), session: SessionClaims = Depends(get_session)) -> dict:
    return answers.prepare(session, body)


@router.post("/ask-friend/answer")
def ask_friend_answer_suggest(body: dict = Body(...), session: SessionClaims = Depends(get_session)) -> dict:
    return answers.suggest(session, body)


@router.get("/ask-friend/reply/{conversation_id}/{turn_index}")
def ask_friend_reply_view(conversation_id: str, turn_index: int,
                          session: SessionClaims = Depends(get_session)) -> dict:
    """An email note's answer page: only the colleague it went to."""
    return email_reply.view(session, conversation_id, turn_index)


@router.post("/ask-friend/reply/{conversation_id}/{turn_index}")
def ask_friend_reply_answer(conversation_id: str, turn_index: int, body: dict = Body(...),
                            session: SessionClaims = Depends(get_session)) -> dict:
    return email_reply.answer(session, conversation_id, turn_index, body)


@router.get("/ask-friend/answers/{answer_id}")
def ask_friend_answer_view(answer_id: str, session: SessionClaims = Depends(get_session)) -> dict:
    return answers.friend_view(session, answer_id)


@router.post("/ask-friend/answers/{answer_id}/decide")
def ask_friend_answer_decide(answer_id: str, body: dict = Body(...),
                             session: SessionClaims = Depends(get_session)) -> dict:
    """The colleague's Share / Don't share from the web (their own session only)."""
    return answers.friend_web(session, answer_id, body)


@router.get("/admin/answers")
def admin_answers(session: SessionClaims = Depends(require_admin)) -> dict:
    return {"answers": answers.review_list(session.org_id, None)}


@router.post("/admin/answers/{answer_id}/approve")
def admin_answer_approve(answer_id: str, body: dict = Body(default={}),
                         session: SessionClaims = Depends(require_admin)) -> dict:
    return answers.approve(session, None, answer_id, body)


@router.post("/admin/answers/{answer_id}/reject")
def admin_answer_reject(answer_id: str, session: SessionClaims = Depends(require_admin)) -> dict:
    return answers.reject(session, None, answer_id)


@router.delete("/admin/answers/{answer_id}")
def admin_answer_remove(answer_id: str, session: SessionClaims = Depends(require_admin)) -> dict:
    return answers.remove(session, None, answer_id)


@router.get("/workspaces/{workspace_id}/answers")
def space_answers(workspace_id: str, session: SessionClaims = Depends(get_session),
                  _owner: str = Depends(require_workspace_owner)) -> dict:
    return {"answers": answers.review_list(session.org_id, workspace_id)}


@router.post("/workspaces/{workspace_id}/answers/{answer_id}/approve")
def space_answer_approve(workspace_id: str, answer_id: str, body: dict = Body(default={}),
                         session: SessionClaims = Depends(get_session),
                         _owner: str = Depends(require_workspace_owner)) -> dict:
    return answers.approve(session, workspace_id, answer_id, body)


@router.post("/workspaces/{workspace_id}/answers/{answer_id}/reject")
def space_answer_reject(workspace_id: str, answer_id: str, session: SessionClaims = Depends(get_session),
                        _owner: str = Depends(require_workspace_owner)) -> dict:
    return answers.reject(session, workspace_id, answer_id)


@router.delete("/workspaces/{workspace_id}/answers/{answer_id}")
def space_answer_remove(workspace_id: str, answer_id: str, session: SessionClaims = Depends(get_session),
                        _owner: str = Depends(require_workspace_owner)) -> dict:
    return answers.remove(session, workspace_id, answer_id)


def slack_decide(payload: dict, act: dict) -> None:
    """Share / Don't share clicked in the bot's DM, after Slack was acknowledged.
    The company comes from the Slack workspace; only the colleague's own Slack
    account counts (``answers.friend_decides``)."""
    from .slack_act import _respond
    from .slack_events import _org_for_team

    team_id = (payload.get("team") or {}).get("id") or (payload.get("user") or {}).get("team_id") or ""
    scope = _org_for_team(team_id)
    slack_user = (payload.get("user") or {}).get("id") or ""
    if scope is None or not slack_user:
        return
    share = act.get("action_id") == answers.SHARE
    moved = answers.friend_decides(scope[0], str(act.get("value") or ""), share, slack_user=slack_user)
    if moved is None:
        text = "This was already decided, or the ask has expired."
    elif share:
        reviewer = "the space's owner" if moved.workspace_id else "an admin"
        text = f"✅ Thanks. Your answer goes to {reviewer} to review before anyone sees it."
    else:
        text = "OK, your answer won't be shared."
    _respond(payload.get("response_url"), text)
