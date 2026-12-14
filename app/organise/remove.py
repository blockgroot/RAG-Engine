"""Move a document the reviewer approved to the TRASH of its tool, as that reviewer,
then forget it in Handbook.

Only on the reviewer's own "Yes" for that one file (the page asks after Keep,
Mark outdated, or on the side of a conflict they picked); nothing is removed
unattended. Trash, never a delete: Drive keeps it for 30 days, and a file
restored there comes back at the next sync (sync lists ``trashed = false``).

Writes use the reviewer's OWN sign-in, never the company's read-only sync
connection (CLAUDE.md: a write is never a shared key): Google (``GOOGLE``: the
company's Google app, full ``drive`` scope; Drive decides what they may change)
or Notion (``NOTION``: Handbook's Notion integration, which needs "Update content";
the pages it may touch are the ones they share at sign-in, in a Notion workspace
the company connected). A refusal is said and nothing in Handbook changes. Only after Drive confirms the
Trash are the document's rows, chunks and embeddings deleted, through the same
store call a sync uses when a file is gone.
"""

from __future__ import annotations

import logging
from dataclasses import replace

import httpx

from ..auth.google_oauth import GoogleOAuthProvider
from ..auth.notion_oauth import NotionOAuthProvider
from ..auth.oauth_state import consume_link_state, create_state, peek_state_workspace
from ..auth.org_apps import google_settings
from ..auth.user_connections import (
    UserTokens, delete_user_connection, fresh_user_token, get_user_token, save_user_connection,
)
from ..core.exceptions import ConfigurationError, OAuthError, OAuthReauthRequiredError
from ..db.connection import get_connection
from ..vectorstore.base import Viewer
from . import review, stale

logger = logging.getLogger(__name__)

#: ``user_connections.provider`` and the sign-in state's provider (never ``"google"``
#: or ``"notion"``, so this sign-in can never finish a source connect, or the reverse).
GOOGLE = "google_cleanup"
NOTION = "notion_cleanup"
#: A document's tool -> the reviewer's sign-in that can move it to Trash.
SIGN_IN = {"google": GOOGLE, "notion": NOTION}
SCOPES = "https://www.googleapis.com/auth/drive"

_FILES = "https://www.googleapis.com/drive/v3/files"
_PAGES = "https://api.notion.com/v1/pages"
_NOTION_VERSION = "2022-06-28"
_TIMEOUT = 20.0


# --- the reviewer's own sign-in ---------------------------------------------------


def _oauth(org_id: str) -> GoogleOAuthProvider:
    return GoogleOAuthProvider(replace(google_settings(org_id), scopes=SCOPES))


def connect_url(org_id: str, user_id: str, workspace_id: str | None, tool: str = "google") -> str:
    """Where "Connect Google/Notion" sends the reviewer. ``ConfigurationError``: no
    app. Google's ``include_granted=False``: this token holds exactly ``SCOPES``."""
    state = create_state(org_id, SIGN_IN[tool], workspace_id, user_id=user_id)
    if tool == "notion":
        return NotionOAuthProvider().authorize_url(state)
    return _oauth(org_id).authorize_url(state, include_granted=False)


def back_page(state: str, tool: str) -> str:
    """Where the sign-in returns (navigation only, never authorizes): the space's
    Cleanup, the admin's, or a file owner's own list (``/cleanup``)."""
    workspace_id = peek_state_workspace(state, provider=SIGN_IN[tool])
    if workspace_id:
        return f"/workspaces/{workspace_id}/organise"
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT u.role FROM oauth_states s JOIN users u ON u.id = s.user_id WHERE s.state = %s",
                (state,),
            ).fetchone()
    except Exception:  # noqa: BLE001 - a nicer redirect must never raise
        row = None
    return "/admin/organise" if row and row[0] == "admin" else "/cleanup"


def finish(code: str, state: str) -> str | None:
    """Google: keep the token for whoever started the sign-in; returns the space
    it started from (navigation only). ``OAuthError``: refused, a missing scope,
    or not the person's own work account."""
    workspace_id = peek_state_workspace(state, provider=GOOGLE)
    org_id, user_id = consume_link_state(state, provider=GOOGLE)
    tokens = _oauth(org_id).exchange_code(code)  # checks the scope was granted
    email = (tokens.external_workspace_id or "").lower()
    from ..auth.users import get_member_by_address

    member = get_member_by_address(email, org_id) if email else None
    if member is None or str(member.id) != str(user_id):
        raise OAuthError("Signed in with a Google account that is not this person's work account")
    save_user_connection(org_id, user_id, GOOGLE, UserTokens(
        access_token=tokens.access_token, refresh_token=tokens.refresh_token,
        expires_at=tokens.expires_at, external_user_id=email, external_user_name=email,
        scopes=(SCOPES,),
    ))
    return workspace_id


def finish_notion(code: str, state: str) -> str | None:
    """Notion: keep the token only for a Notion workspace this company connected
    (else company pages could be trashed in someone else's workspace, or the
    reverse). ``OAuthError`` otherwise."""
    workspace_id = peek_state_workspace(state, provider=NOTION)
    org_id, user_id = consume_link_state(state, provider=NOTION)
    tokens = NotionOAuthProvider().exchange_code(code)
    with get_connection() as conn:
        ours = conn.execute(
            "SELECT 1 FROM oauth_connections WHERE org_id = %s AND provider = 'notion'"
            " AND external_workspace_id = %s LIMIT 1",
            (org_id, tokens.external_workspace_id),
        ).fetchone()
    if ours is None:
        raise OAuthError("Signed in to a Notion workspace this company hasn't connected")
    save_user_connection(org_id, user_id, NOTION, UserTokens(
        access_token=tokens.access_token, refresh_token=None, expires_at=None,
        external_user_id=tokens.external_workspace_id,
        external_user_name=tokens.external_workspace_name or "Notion", scopes=(),
    ))
    return workspace_id


def connected(org_id: str, user_id: str) -> dict[str, bool]:
    """Which tools the reviewer has signed in to for moving files to Trash."""
    out = {}
    for tool, provider in SIGN_IN.items():
        try:
            get_user_token(org_id, user_id, provider)  # raises when never connected or broken
            out[tool] = True
        except (ConfigurationError, OAuthReauthRequiredError):
            out[tool] = False
    return out


def disconnect(org_id: str, user_id: str, tool: str = "google") -> bool:
    """Revoke the grant at Google (Notion has no revoke call), then forget it."""
    if tool == "google":
        try:
            token = get_user_token(org_id, user_id, GOOGLE)
            httpx.post("https://oauth2.googleapis.com/revoke", timeout=_TIMEOUT,
                       params={"token": token.refresh_token or token.access_token})
        except (ConfigurationError, OAuthReauthRequiredError, httpx.HTTPError) as exc:
            logger.info("organise: Google revoke skipped: %s", exc)
    return delete_user_connection(org_id, user_id, SIGN_IN[tool])


# --- Drive and Notion ---------------------------------------------------------------


class Refused(Exception):
    """The tool did not move it to Trash; the message is for the reviewer."""


class NotConnected(Exception):
    """The reviewer has not signed in to this tool (``args[0]``) for Trash."""


def trash_file(token: str, file_id: str) -> None:
    """Move one Drive file to Trash. A timeout is UNKNOWN (sent, no answer): said,
    never retried, and Handbook keeps the document until a sync sees it gone."""
    try:
        r = httpx.patch(f"{_FILES}/{file_id}", params={"supportsAllDrives": "true", "fields": "id,trashed"},
                        json={"trashed": True}, timeout=_TIMEOUT,
                        headers={"Authorization": f"Bearer {token}"})
    except httpx.TimeoutException as exc:
        raise Refused("Google didn't answer in time. Check the file in Drive before trying again.") from exc
    except httpx.HTTPError as exc:
        raise Refused("Couldn't reach Google Drive. Nothing was moved.") from exc
    if r.status_code >= 400:
        # 404 is "not found or not yours to open", never "already gone" (CLAUDE.md).
        raise Refused({
            403: "Drive won't let you move this file to Trash. Its owner can.",
            404: "Drive says this file isn't there, or you can't open it.",
        }.get(r.status_code, f"Drive refused it ({r.status_code}). Nothing was moved."))
    if not r.json().get("trashed"):
        raise Refused("Drive didn't move it to Trash. Nothing was changed.")


def trash_page(token: str, page_id: str) -> None:
    """Move one Notion page to Trash (``archived``: Notion's Trash, restorable
    there for 30 days). A timeout is unknown, as for Drive."""
    try:
        r = httpx.patch(f"{_PAGES}/{page_id}", json={"archived": True}, timeout=_TIMEOUT,
                        headers={"Authorization": f"Bearer {token}", "Notion-Version": _NOTION_VERSION})
    except httpx.TimeoutException as exc:
        raise Refused("Notion didn't answer in time. Check the page in Notion before trying again.") from exc
    except httpx.HTTPError as exc:
        raise Refused("Couldn't reach Notion. Nothing was moved.") from exc
    if r.status_code >= 400:
        raise Refused({
            401: "Your Notion sign-in has stopped working. Connect Notion again.",
            403: "Notion won't let Handbook move this page. Remove it in Notion.",
            404: "Notion can't find this page for you: share it with Handbook when you connect Notion, or remove it in Notion.",
        }.get(r.status_code, f"Notion refused it ({r.status_code}). Nothing was moved."))
    body = r.json()
    if not (body.get("archived") or body.get("in_trash")):
        raise Refused("Notion didn't move it to Trash. Nothing was changed.")


# --- which document may be removed -------------------------------------------------


def _check(conn, org_id: str, workspace_id: str | None, doc_id: str, viewer: Viewer) -> dict:
    """The document, if the reviewer may remove it here: a copy or old version a
    decision REPLACED (never the kept one), one side of an open conflict, or a
    possibly outdated file listed for them (``stale.py``). Every
    document of that pair must be one they can open in this scope, as on the page.
    ``NotReviewable`` otherwise (one answer for "not yours" and "not there")."""
    rows = conn.execute(
        f"""
        SELECT doc_a::text, doc_b::text FROM duplicate_pairs
         WHERE org_id = %s AND {review.SCOPE} AND (doc_a = %s OR doc_b = %s)
           AND ((status = 'resolved' AND kept_doc IS NOT NULL AND kept_doc <> %s)
                OR (status = 'open' AND verdict = 'conflict'))
        """,
        (org_id, workspace_id, doc_id, doc_id, doc_id),
    ).fetchall()
    for a, b in rows:
        try:
            review.check_group(conn, org_id, workspace_id, [a, b], viewer)
        except review.NotReviewable:
            continue
        return review.documents(conn, org_id, [doc_id], viewer)[doc_id]
    if review.switch(org_id, workspace_id)["enabled"] and stale.is_stale(conn, org_id, workspace_id, doc_id, viewer):
        return review.documents(conn, org_id, [doc_id], viewer)[doc_id]
    raise review.NotReviewable("not a replaced copy, a conflict or a possibly outdated file you can open here")


def remove(org_id: str, workspace_id: str | None, doc_id: str, viewer: Viewer, user_id: str) -> dict:
    """Move one approved document to Trash as the reviewer, then delete it in
    Handbook. ``NotReviewable``: not removable here. ``Refused``: the tool said no
    (or the tool is one Handbook can't trash). ``NotConnected``: the reviewer has
    not signed in to that tool."""
    with get_connection() as conn:
        doc = _check(conn, org_id, workspace_id, doc_id, viewer)
        file_id = conn.execute(
            "SELECT source_external_id FROM documents WHERE org_id = %s AND id = %s",
            (org_id, doc_id),
        ).fetchone()[0]
    tool = doc["provider"]
    if tool not in SIGN_IN or not file_id:
        raise Refused("Handbook can't move this one to Trash. Remove it in its tool.")
    try:
        token = fresh_user_token(org_id, user_id, SIGN_IN[tool])
    except (ConfigurationError, OAuthReauthRequiredError) as exc:
        raise NotConnected(tool) from exc
    (trash_page if tool == "notion" else trash_file)(token, file_id)
    from ..vectorstore import build_vector_store

    build_vector_store().delete_source_documents(org_id, doc["provider"], [file_id], workspace_id)
    logger.info("organise: moved a document to Trash (org %s)", org_id)
    return {"removed": True, "title": doc["title"]}
