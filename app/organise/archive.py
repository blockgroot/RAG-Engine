"""Archive the copies a reviewer did not keep, in Google Drive, as THAT reviewer.

Never a delete. Each old copy is marked "Replaced by …" (a line at the top of a
Google Doc, and the file's description), renamed "Old – …", and moved into an
``Archive`` folder in the SAME parent folder: Drive inherits sharing from the
folder, so a subfolder keeps the audience while a folder elsewhere would change
it. The file keeps its ID, so old links still open it.

Writes use the reviewer's OWN Google sign-in (``PROVIDER``, the company's
internal app, full ``drive`` scope), never the company's read-only sync
connection (CLAUDE.md: a write is never a shared or admin key). Google decides
what they may change: a file they cannot edit is skipped and named, for its
owner. What was done is kept (``archived_copies.undo``) so Restore reverses it.
Notion copies are not written to: the reviewer archives them in Notion.
"""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import date

import httpx

from ..auth.google_oauth import GoogleOAuthProvider
from ..auth.oauth_state import consume_link_state, create_state, peek_state_workspace
from ..auth.org_apps import google_settings
from ..auth.user_connections import (
    UserTokens, delete_user_connection, fresh_user_token, get_user_token, save_user_connection,
)
from ..core.exceptions import ConfigurationError, OAuthError, OAuthReauthRequiredError
from ..db.connection import get_connection
from ..vectorstore.base import Viewer
from . import review

logger = logging.getLogger(__name__)

#: ``user_connections.provider`` and the sign-in state's provider (never ``"google"``,
#: so this sign-in can never finish a Drive source connect, or the reverse).
PROVIDER = "google_archive"
SCOPES = "https://www.googleapis.com/auth/drive"
#: Prefix of an archived copy's title.
OLD = "Old – "
ARCHIVE_FOLDER = "Archive"

_FILES = "https://www.googleapis.com/drive/v3/files"
_DOCS = "https://docs.googleapis.com/v1/documents"
_FOLDER = "application/vnd.google-apps.folder"
_GOOGLE_DOC = "application/vnd.google-apps.document"
_TIMEOUT = 20.0


# --- the reviewer's own sign-in ---------------------------------------------------


def _oauth(org_id: str) -> GoogleOAuthProvider:
    return GoogleOAuthProvider(replace(google_settings(org_id), scopes=SCOPES))


def connect_url(org_id: str, user_id: str, workspace_id: str | None) -> str:
    """Where "Connect Google" sends the reviewer. ``ConfigurationError``: no Google app.
    ``include_granted=False``: this token holds exactly ``SCOPES``."""
    state = create_state(org_id, PROVIDER, workspace_id, user_id=user_id)
    return _oauth(org_id).authorize_url(state, include_granted=False)


def finish(code: str, state: str) -> str | None:
    """Keep the token for whoever started the sign-in; returns the space it
    started from (navigation only). ``OAuthError``: refused, a missing scope, or
    not the person's own work account."""
    workspace_id = peek_state_workspace(state, provider=PROVIDER)
    org_id, user_id = consume_link_state(state, provider=PROVIDER)
    tokens = _oauth(org_id).exchange_code(code)  # checks the scope was granted
    email = (tokens.external_workspace_id or "").lower()
    from ..auth.users import get_member_by_address

    member = get_member_by_address(email, org_id) if email else None
    if member is None or str(member.id) != str(user_id):
        raise OAuthError("Signed in with a Google account that is not this person's work account")
    save_user_connection(org_id, user_id, PROVIDER, UserTokens(
        access_token=tokens.access_token, refresh_token=tokens.refresh_token,
        expires_at=tokens.expires_at, external_user_id=email, external_user_name=email,
        scopes=(SCOPES,),
    ))
    return workspace_id


def connected(org_id: str, user_id: str) -> bool:
    try:
        get_user_token(org_id, user_id, PROVIDER)  # raises when never connected or broken
        return True
    except (ConfigurationError, OAuthReauthRequiredError):
        return False


def disconnect(org_id: str, user_id: str) -> bool:
    """Revoke the grant at Google, then forget it."""
    try:
        token = get_user_token(org_id, user_id, PROVIDER)
        httpx.post("https://oauth2.googleapis.com/revoke", timeout=_TIMEOUT,
                   params={"token": token.refresh_token or token.access_token})
    except (ConfigurationError, OAuthReauthRequiredError, httpx.HTTPError) as exc:
        logger.info("organise: Google revoke skipped: %s", exc)
    return delete_user_connection(org_id, user_id, PROVIDER)


# --- Drive ------------------------------------------------------------------------


class DriveRefused(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _call(token: str, method: str, url: str, **kw) -> dict:
    params = kw.pop("params", {})
    if url.startswith(_FILES):  # Drive only: the Docs API refuses an unknown parameter
        params = {"supportsAllDrives": "true", **params}
    try:
        r = httpx.request(method, url, params=params, timeout=_TIMEOUT,
                          headers={"Authorization": f"Bearer {token}"}, **kw)
    except httpx.TimeoutException as exc:
        # Sent but unanswered: unknown, never retried (CLAUDE.md).
        raise DriveRefused(0, "Google didn't answer in time. Check the file before trying again.") from exc
    except httpx.HTTPError as exc:
        raise DriveRefused(0, "Couldn't reach Google Drive.") from exc
    if r.status_code >= 400:
        raise DriveRefused(r.status_code, {
            403: "You can't change this file in Drive. Its owner can archive it.",
            404: "Drive says this file isn't there, or you can't open it.",
        }.get(r.status_code, f"Drive refused it ({r.status_code})."))
    return r.json() if r.content else {}


def _archive_folder(token: str, parent: str) -> str:
    """The ``Archive`` folder in ``parent``, made if missing."""
    q = (f"'{parent}' in parents and name = '{ARCHIVE_FOLDER}' "
         f"and mimeType = '{_FOLDER}' and trashed = false")
    found = _call(token, "GET", _FILES, params={
        "q": q, "fields": "files(id)", "pageSize": "1",
        "includeItemsFromAllDrives": "true", "corpora": "allDrives",
    }).get("files") or []
    if found:
        return found[0]["id"]
    return _call(token, "POST", _FILES, params={"fields": "id"},
                 json={"name": ARCHIVE_FOLDER, "mimeType": _FOLDER, "parents": [parent]})["id"]


def _utf16_len(text: str) -> int:
    """Docs indexes count UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def archive_file(token: str, file_id: str, replaced_by: str, kept_uri: str | None,
                 reviewer: str) -> dict:
    """Mark, rename and move one file. Returns ``undo``: what was done, in order.
    Raises ``DriveRefused`` before the first change; a refusal after one is
    recorded in ``undo["stopped"]`` so Restore can still reverse what happened."""
    meta = _call(token, "GET", f"{_FILES}/{file_id}", params={
        "fields": "id,name,description,mimeType,parents,capabilities(canEdit,canRename)"})
    if not (meta.get("capabilities") or {}).get("canEdit"):
        raise DriveRefused(403, "You can't change this file in Drive. Its owner can archive it.")
    note = f"Replaced by “{replaced_by}”" + (f": {kept_uri}" if kept_uri else "")
    undo: dict = {"file_id": file_id, "name": meta.get("name"),
                  "description": meta.get("description")}
    if meta.get("mimeType") == _GOOGLE_DOC:
        banner = f"{note}\nArchived by Handbook on {date.today():%d %b %Y} for {reviewer}.\n\n"
        try:
            _call(token, "POST", f"{_DOCS}/{file_id}:batchUpdate", json={"requests": [
                {"insertText": {"location": {"index": 1}, "text": banner}}]})
            undo["banner"] = banner
        except DriveRefused as exc:  # e.g. a Doc opening with a table: still rename and move
            logger.info("organise: banner not added to %s: %s", file_id, exc)
    try:
        _call(token, "PATCH", f"{_FILES}/{file_id}", params={"fields": "id"}, json={
            "name": f"{OLD}{meta.get('name') or ''}", "description": note})
        undo["renamed"] = True
        parent = (meta.get("parents") or [None])[0]
        if parent:
            folder = _archive_folder(token, parent)
            _call(token, "PATCH", f"{_FILES}/{file_id}",
                  params={"addParents": folder, "removeParents": parent, "fields": "id"})
            undo.update(parent=parent, folder=folder)
    except DriveRefused as exc:
        undo["stopped"] = str(exc)
    return undo


def restore_file(token: str, undo: dict) -> None:
    """Reverse ``archive_file``: move back, rename back, remove the banner. A
    step whose result was changed since (renamed again, banner edited) is left."""
    file_id = undo["file_id"]
    if undo.get("folder") and undo.get("parent"):
        _call(token, "PATCH", f"{_FILES}/{file_id}", params={
            "addParents": undo["parent"], "removeParents": undo["folder"], "fields": "id"})
    if undo.get("renamed"):
        current = _call(token, "GET", f"{_FILES}/{file_id}", params={"fields": "name"}).get("name")
        if current == f"{OLD}{undo.get('name') or ''}":
            _call(token, "PATCH", f"{_FILES}/{file_id}", params={"fields": "id"},
                  json={"name": undo.get("name"), "description": undo.get("description") or ""})
    banner = undo.get("banner")
    if banner:
        doc = _call(token, "GET", f"{_DOCS}/{file_id}")
        start = "".join(
            run.get("textRun", {}).get("content", "")
            for block in (doc.get("body") or {}).get("content", [])
            for run in (block.get("paragraph") or {}).get("elements", [])
        )
        if start.startswith(banner):
            _call(token, "POST", f"{_DOCS}/{file_id}:batchUpdate", json={"requests": [
                {"deleteContentRange": {"range": {"startIndex": 1, "endIndex": 1 + _utf16_len(banner)}}}]})


# --- the group --------------------------------------------------------------------


def archive_group(org_id: str, workspace_id: str | None, doc_ids: list[str], viewer: Viewer,
                  user_id: str, reviewer: str) -> list[dict]:
    """Archive every Drive copy of a DECIDED group except the kept one.

    Same checks as a decision (the reviewer can open every document, all in
    this scope), and the group must have been kept. ``ConfigurationError`` /
    ``OAuthReauthRequiredError``: the reviewer has not connected Google.
    Returns one ``{"id", "title", "status", "reason"}`` per other copy.
    """
    with get_connection() as conn:
        review.check_group(conn, org_id, workspace_id, doc_ids, viewer)
        row = conn.execute(
            f"""
            SELECT kept_doc::text FROM duplicate_pairs
             WHERE org_id = %s AND {review.SCOPE} AND status = 'resolved'
               AND doc_a = ANY(%s::uuid[]) AND doc_b = ANY(%s::uuid[]) AND kept_doc IS NOT NULL
             LIMIT 1
            """,
            (org_id, workspace_id, doc_ids, doc_ids),
        ).fetchone()
        if row is None:
            raise review.NotReviewable("choose the copy to keep first")
        kept = row[0]
        docs = {r[0]: r[1:] for r in conn.execute(
            "SELECT id::text, title, source_provider, source_external_id, source_uri, "
            "EXISTS (SELECT 1 FROM archived_copies a WHERE a.org_id = d.org_id AND a.document_id = d.id) "
            "FROM documents d WHERE d.org_id = %s AND d.id = ANY(%s::uuid[])",
            (org_id, doc_ids),
        ).fetchall()}

    token = fresh_user_token(org_id, user_id, PROVIDER)
    kept_title, _, _, kept_uri, _ = docs[kept]
    results = []
    for doc_id in doc_ids:
        if doc_id == kept:
            continue
        title, provider, file_id, _uri, done = docs[doc_id]
        result = {"id": doc_id, "title": title, "status": "skipped", "reason": None}
        results.append(result)
        if done:
            result.update(status="archived", reason="Already archived.")
            continue
        if provider != "google" or not file_id:
            result["reason"] = "Archive this one in Notion: Handbook doesn't change Notion pages."
            continue
        try:
            undo = archive_file(token, file_id, kept_title, kept_uri, reviewer)
        except DriveRefused as exc:
            result["reason"] = str(exc)
            continue
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO archived_copies (org_id, workspace_id, document_id, kept_doc, archived_by, undo) "
                "VALUES (%s, %s, %s, %s, %s, %s::jsonb) ON CONFLICT (org_id, document_id) DO NOTHING",
                (org_id, workspace_id, doc_id, kept, user_id, json.dumps(undo)),
            )
        result.update(status="partly" if undo.get("stopped") else "archived", reason=undo.get("stopped"))
    return results


def restore(org_id: str, workspace_id: str | None, document_id: str, viewer: Viewer,
            user_id: str) -> None:
    """Undo an archive. Anyone who reviews this scope and can open the file may."""
    with get_connection() as conn:
        docs = review.documents(conn, org_id, [document_id], viewer)
        doc = docs.get(document_id)
        row = conn.execute(
            f"SELECT undo FROM archived_copies WHERE org_id = %s AND document_id = %s AND {review.SCOPE}",
            (org_id, document_id, workspace_id),
        ).fetchone()
    if row is None or doc is None or not doc["visible"]:
        raise review.NotReviewable("nothing archived here you can open")
    restore_file(fresh_user_token(org_id, user_id, PROVIDER), row[0])
    with get_connection() as conn:
        conn.execute("DELETE FROM archived_copies WHERE org_id = %s AND document_id = %s",
                     (org_id, document_id))

