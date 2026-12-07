"""Organise (users: Cleanup): the switch and the review of copies, conflicting
figures and old versions, for whoever can fix a scope.

Company-wide: an admin. A space: its OWNER (a non-member gets 403). The
reviewer's own ``Viewer`` decides which groups they see and may decide on.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..auth.session import SessionClaims
from ..organise import review
from .deps import get_session, require_admin, require_workspace_owner, viewer_for

router = APIRouter(tags=["organise"])


class SwitchRequest(BaseModel):
    enabled: bool


class DecisionRequest(BaseModel):
    documents: list[uuid.UUID] = Field(min_length=2, max_length=review.MAX_DECISION_DOCS)


class KeepRequest(DecisionRequest):
    keep: uuid.UUID


def _page(session: SessionClaims, workspace_id: str | None) -> dict:
    state = review.switch(session.org_id, workspace_id)
    viewer = viewer_for(session)
    if not state["enabled"]:
        # Off: nothing new to review; what was decided stays listed.
        return {**state, "groups": [], "conflicts": [], "outdated": [], "hidden": 0, "more": False,
                "decided": review.decided(session.org_id, workspace_id, viewer)}
    return {**state, **review.groups(session.org_id, workspace_id, viewer)}


def _decide(session: SessionClaims, workspace_id: str | None, body: DecisionRequest,
            kept: uuid.UUID | None = None) -> dict:
    ids = [str(d) for d in body.documents]
    viewer = viewer_for(session)
    try:
        if kept is None:
            n = review.dismiss(session.org_id, workspace_id, ids, viewer, session.user_id)
        else:
            n = review.keep(session.org_id, workspace_id, ids, str(kept), viewer, session.user_id)
    except review.NotReviewable as exc:
        # One answer for "not yours" and "not there": nothing about other scopes leaks.
        raise HTTPException(status_code=404, detail="No such group to review") from exc
    return {"decided": n}


# --- company (admin) ------------------------------------------------------------


@router.get("/admin/organise")
def admin_organise(session: SessionClaims = Depends(require_admin)):
    return _page(session, None)


@router.put("/admin/organise")
def admin_set_organise(body: SwitchRequest, session: SessionClaims = Depends(require_admin)):
    review.set_switch(session.org_id, None, body.enabled, session.user_id)
    return review.switch(session.org_id, None)


@router.post("/admin/organise/dismiss")
def admin_dismiss(body: DecisionRequest, session: SessionClaims = Depends(require_admin)):
    return _decide(session, None, body)


@router.post("/admin/organise/keep")
def admin_keep(body: KeepRequest, session: SessionClaims = Depends(require_admin)):
    return _decide(session, None, body, body.keep)


# --- a space (its owner) -----------------------------------------------------------


@router.get("/workspaces/{workspace_id}/organise")
def space_organise(workspace_id: str, session: SessionClaims = Depends(get_session),
                   _owner: str = Depends(require_workspace_owner)):
    return _page(session, workspace_id)


@router.put("/workspaces/{workspace_id}/organise")
def space_set_organise(workspace_id: str, body: SwitchRequest,
                       session: SessionClaims = Depends(get_session),
                       _owner: str = Depends(require_workspace_owner)):
    """The owner can only narrow: "on" here means "not switched off", and does
    nothing while the company has it off."""
    review.set_switch(session.org_id, workspace_id, body.enabled, session.user_id)
    return review.switch(session.org_id, workspace_id)


@router.post("/workspaces/{workspace_id}/organise/dismiss")
def space_dismiss(workspace_id: str, body: DecisionRequest,
                  session: SessionClaims = Depends(get_session),
                  _owner: str = Depends(require_workspace_owner)):
    return _decide(session, workspace_id, body)


@router.post("/workspaces/{workspace_id}/organise/keep")
def space_keep(workspace_id: str, body: KeepRequest,
               session: SessionClaims = Depends(get_session),
               _owner: str = Depends(require_workspace_owner)):
    return _decide(session, workspace_id, body, body.keep)
