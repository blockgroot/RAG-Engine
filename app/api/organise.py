"""Organise (users: Cleanup): the switch and the review of copies, conflicting
figures and old versions, for whoever can fix a scope.

Company-wide: an admin. A space: its OWNER (a non-member gets 403). The
reviewer's own ``Viewer`` decides which groups they see and may decide on.
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from ..auth.session import SessionClaims
from ..core.exceptions import ProviderError
from ..organise import owners, remove, review, stale
from .deps import get_session, require_admin, require_workspace_owner, viewer_for

router = APIRouter(tags=["organise"])


class SwitchRequest(BaseModel):
    enabled: bool


class DecisionRequest(BaseModel):
    documents: list[uuid.UUID] = Field(min_length=2, max_length=review.MAX_DECISION_DOCS)


class KeepRequest(DecisionRequest):
    keep: uuid.UUID


class RemoveRequest(BaseModel):
    document: uuid.UUID


class RestoreRequest(BaseModel):
    provider: Literal["google", "notion"]
    external_id: str = Field(min_length=1, max_length=200)


def _page(session: SessionClaims, workspace_id: str | None) -> dict:
    state = review.switch(session.org_id, workspace_id)
    state["connected"] = remove.connected(session.org_id, session.user_id)
    viewer = viewer_for(session)
    if not state["enabled"]:
        # Off: nothing new to review; what was decided stays listed.
        return {**state, "groups": [], "conflicts": [], "outdated": [], "stale": [], "hidden": 0,
                "more": False, "decided": review.decided(session.org_id, workspace_id, viewer),
                "removed": owners.removed(session.org_id, workspace_id)}
    page = review.groups(session.org_id, workspace_id, viewer)
    page["stale"], more = stale.listed(session.org_id, workspace_id, viewer)
    owners.annotate(session.org_id, page)  # which items wait on their owner first
    return {**state, **page, "more": page["more"] or more,
            "removed": owners.removed(session.org_id, workspace_id)}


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
    owners.done(session.org_id, ids)
    return {"decided": n}


def _remove(session: SessionClaims, workspace_id: str | None, body: RemoveRequest) -> dict:
    """Move ONE document the reviewer said Yes to into its tool's Trash."""
    try:
        return remove.remove(session.org_id, workspace_id, str(body.document), viewer_for(session),
                             session.user_id)
    except review.NotReviewable as exc:
        raise HTTPException(status_code=404, detail="Nothing here to remove") from exc
    except remove.NotConnected as exc:
        raise HTTPException(status_code=409, detail=f"{exc.args[0]}_not_connected") from exc
    except remove.Refused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _still_current(session: SessionClaims, workspace_id: str | None, body: RemoveRequest) -> dict:
    """A possibly outdated file is still right: not listed again for a year."""
    if not review.switch(session.org_id, workspace_id)["enabled"]:
        raise HTTPException(status_code=404, detail="Nothing here to keep")
    try:
        stale.still_current(session.org_id, workspace_id, str(body.document), viewer_for(session),
                            session.user_id)
    except stale.NotStale as exc:
        raise HTTPException(status_code=404, detail="Nothing here to keep") from exc
    owners.done(session.org_id, [str(body.document)])
    return {"decided": 1}


def _remove_from_handbook(session: SessionClaims, workspace_id: str | None, body: RemoveRequest) -> dict:
    """Forget ONE file in Handbook only; it stays in its tool (its owner can trash it)."""
    try:
        return owners.remove_from_handbook(session.org_id, workspace_id, str(body.document),
                                           viewer_for(session), session.user_id)
    except review.NotReviewable as exc:
        raise HTTPException(status_code=404, detail="Nothing here to remove") from exc


def _restore(session: SessionClaims, workspace_id: str | None, body: RestoreRequest) -> dict:
    """Undo a removal from Handbook: the next sync brings the file back."""
    if not owners.restore(session.org_id, workspace_id, body.provider, body.external_id):
        raise HTTPException(status_code=404, detail="Nothing here to restore")
    return {"restored": True}


# --- the reviewer's own sign-in, per tool ---------------------------------------------


@router.get("/organise/{tool}/connect")
def organise_connect(tool: Literal["google", "notion"], workspace_id: uuid.UUID | None = None,
                     session: SessionClaims = Depends(get_session)):
    """Sign in to Google or Notion as yourself, so Handbook can move files you
    approve to Trash (``workspace_id``: the page to come back to)."""
    try:
        url = remove.connect_url(session.org_id, session.user_id,
                                 str(workspace_id) if workspace_id else None, tool)
    except ProviderError as exc:  # no app, or its stored secret can't be read
        raise HTTPException(status_code=409, detail=f"{tool}_app_missing") from exc
    return RedirectResponse(url=url)


@router.delete("/organise/{tool}")
def organise_disconnect(tool: Literal["google", "notion"],
                        session: SessionClaims = Depends(get_session)) -> dict:
    return {"deleted": remove.disconnect(session.org_id, session.user_id, tool)}


# --- a file's owner: their own files, in every scope they belong to ---------------------


def _owner_scope(session: SessionClaims, ids: list[str]) -> str | None:
    try:
        return owners.scope_of(session.org_id, session.user_id, ids)
    except owners.NotYours as exc:
        raise HTTPException(status_code=404, detail="No such files waiting on you") from exc


@router.get("/organise/mine")
def my_organise(session: SessionClaims = Depends(get_session)):
    """The files Cleanup asks this person about, because they own them."""
    return {**owners.mine(session.org_id, session.user_id, viewer_for(session)),
            "connected": remove.connected(session.org_id, session.user_id)}


@router.post("/organise/mine/dismiss")
def my_dismiss(body: DecisionRequest, session: SessionClaims = Depends(get_session)):
    return _decide(session, _owner_scope(session, [str(d) for d in body.documents]), body)


@router.post("/organise/mine/keep")
def my_keep(body: KeepRequest, session: SessionClaims = Depends(get_session)):
    return _decide(session, _owner_scope(session, [str(d) for d in body.documents]), body, body.keep)


@router.post("/organise/mine/still-current")
def my_still_current(body: RemoveRequest, session: SessionClaims = Depends(get_session)):
    return _still_current(session, _owner_scope(session, [str(body.document)]), body)


@router.post("/organise/mine/remove")
def my_remove(body: RemoveRequest, session: SessionClaims = Depends(get_session)):
    """Their own file to Trash. After Keep the replaced copy is no longer asked
    about, so it is accepted when it was theirs in that decision."""
    ws = _owner_scope_or_decided(session, str(body.document))
    return _remove(session, ws, body)


def _owner_scope_or_decided(session: SessionClaims, doc_id: str) -> str | None:
    """A file waiting on them, or a copy they just replaced by Keep (its ask is gone)."""
    try:
        return owners.scope_of(session.org_id, session.user_id, [doc_id])
    except owners.NotYours:
        ws = owners.replaced_by_owner(session.org_id, session.user_id, doc_id)
        if ws is owners.NONE:
            raise HTTPException(status_code=404, detail="No such files waiting on you") from None
        return ws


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


@router.post("/admin/organise/still-current")
def admin_still_current(body: RemoveRequest, session: SessionClaims = Depends(require_admin)):
    return _still_current(session, None, body)


@router.post("/admin/organise/remove")
def admin_remove(body: RemoveRequest, session: SessionClaims = Depends(require_admin)):
    return _remove(session, None, body)


@router.post("/admin/organise/remove-from-handbook")
def admin_remove_from_handbook(body: RemoveRequest, session: SessionClaims = Depends(require_admin)):
    return _remove_from_handbook(session, None, body)


@router.post("/admin/organise/restore")
def admin_restore(body: RestoreRequest, session: SessionClaims = Depends(require_admin)):
    return _restore(session, None, body)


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


@router.post("/workspaces/{workspace_id}/organise/remove")
def space_remove(workspace_id: str, body: RemoveRequest,
                 session: SessionClaims = Depends(get_session),
                 _owner: str = Depends(require_workspace_owner)):
    return _remove(session, workspace_id, body)


@router.post("/workspaces/{workspace_id}/organise/remove-from-handbook")
def space_remove_from_handbook(workspace_id: str, body: RemoveRequest,
                               session: SessionClaims = Depends(get_session),
                               _owner: str = Depends(require_workspace_owner)):
    return _remove_from_handbook(session, workspace_id, body)


@router.post("/workspaces/{workspace_id}/organise/restore")
def space_restore(workspace_id: str, body: RestoreRequest,
                  session: SessionClaims = Depends(get_session),
                  _owner: str = Depends(require_workspace_owner)):
    return _restore(session, workspace_id, body)


@router.post("/workspaces/{workspace_id}/organise/still-current")
def space_still_current(workspace_id: str, body: RemoveRequest,
                        session: SessionClaims = Depends(get_session),
                        _owner: str = Depends(require_workspace_owner)):
    return _still_current(session, workspace_id, body)
