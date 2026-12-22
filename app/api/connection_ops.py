"""Connection lifecycle helpers shared by admin and space routes, so they never drift."""

from __future__ import annotations

import logging

from fastapi import HTTPException

from ..auth import delete_connection, get_connection_config
from ..auth.credentials import (
    clear_needs_reauth,
    looks_like_auth_failure,
    mark_needs_reauth,
)
from ..core.exceptions import ConfigurationError, OAuthReauthRequiredError, SourceError
from ..db.connection import get_connection
from ..sources.factory import INDEXED_PROVIDERS
from ..sources.google_drive_utils import MAX_DRIVE_FOLDERS, drive_folder_ids, preflight_folder_sharing
from ..vectorstore import build_vector_store

logger = logging.getLogger(__name__)

# Providers that store documents (GitHub is live-only). From the factory: a
# hand-kept list omitted Linear, which kept answering after disconnect.
_INDEXED_PROVIDERS = frozenset(INDEXED_PROVIDERS)


def purge_provider_documents(
    org_id: str, provider: str, *, workspace_id: str | None = None
) -> int:
    """Delete every indexed doc for ``provider`` in this org/workspace scope."""
    if provider not in _INDEXED_PROVIDERS:
        return 0
    store = build_vector_store()
    return store.delete_all_source_documents(
        org_id, provider, workspace_id=workspace_id
    )


def disconnect_connection(
    org_id: str,
    connection_id: str,
    *,
    workspace_id: str | None = None,
) -> dict:
    """Delete the connection and purge its indexed documents.

    Returns ``{provider, documents_purged}``; ``ConfigurationError`` if missing or out of scope.
    """
    provider = delete_connection(org_id, connection_id, workspace_id=workspace_id)
    purged = purge_provider_documents(org_id, provider, workspace_id=workspace_id)
    # Graph entities still NAME things from this source; purge them too.
    try:
        from ..graph.builder import purge_provider

        purge_provider(org_id, workspace_id, provider)
    except Exception:  # noqa: BLE001 - logged; the documents are already gone
        logger.warning("Could not purge graph rows after a disconnect", exc_info=True)
    return {"provider": provider, "documents_purged": purged}


def drive_folder_values(body: dict) -> list[str]:
    """The picked folders (links or ids): ``folder_urls``, or one ``folder_url``
    as before. The whole list is saved; a folder left out is dropped."""
    from .validation import MAX_URL_CHARS, bounded

    raw = body.get("folder_urls")
    if raw is None:
        raw = [body.get("folder_url") or ""]
    if not isinstance(raw, list) or not all(isinstance(v, str) for v in raw) or len(raw) > MAX_DRIVE_FOLDERS:
        raise HTTPException(status_code=400,
                            detail=f"folder_urls must be a list of at most {MAX_DRIVE_FOLDERS} folder links or ids")
    return [bounded(v.strip(), field="folder_urls", limit=MAX_URL_CHARS) for v in raw]


def saved_drive_folders(org_id: str, provider: str, *, workspace_id: str | None = None) -> list[str]:
    return drive_folder_ids(get_connection_config(org_id, provider, workspace_id=workspace_id))


def drive_folders_dropped(before: list[str], config: dict) -> bool:
    """A saved folder is no longer picked (adding one is not a change).

    Nothing is purged: the sync this save queues lists the kept folders and
    removes only the files no longer listed, so the kept ones are not re-embedded.
    """
    return bool(before) and not set(before) <= set(drive_folder_ids(config))


def drive_sharing_for(token: str, config: dict, before: list[str]) -> dict | None:
    """The first sharing warning among the NEWLY picked folders (those were just chosen)."""
    folders = config.get("folders") or []
    for f in folders:
        if f["id"] not in before:
            report = drive_sharing_report(token, f["id"], name=f["name"] if len(folders) > 1 else None)
            if report:
                return report
    return None


def drive_sharing_report(token: str, folder_id: str, name: str | None = None) -> dict | None:
    """A warning if this folder has files whose sharing we cannot read.

    Returned by both folder-save routes so whoever picks the folder sees it
    then. ``None`` when all is readable, the folder is empty, or the check
    failed: a warning on a healthy folder teaches people to dismiss it.
    """
    report = preflight_folder_sharing(token, folder_id)
    if report["failed"] or not report["unreadable"]:
        return None

    n, checked = report["unreadable"], report["checked"]
    files = "file" if n == 1 else "files"
    scope = f"{n} of the {checked} files" if n < checked else (
        "The file" if n == 1 else f"All {n} files"
    )
    more = " We only checked the top of this folder, so there may be more." if report["truncated"] else ""
    return {
        "kind": "permissions",
        "count": n,
        "checked": checked,
        "files": report["files"],
        "truncated": report["truncated"],
        "title": f"Only you will see {n} {files} in {name or 'this folder'}",
        # Consequence first, no jargon. "Only you": such a file is indexed for the
        # connected account alone (`DocAccess.owner_only`), not left out.
        "detail": (
            f"{scope} we looked at don\u2019t tell us who they\u2019re shared with, so "
            "Handbook adds them for the connected Google account only. Anyone "
            "else in this space will be told the document isn\u2019t shared with "
            f"them.{more}"
        ),
        "fix": (
            "Google only shares that with an owner or editor. Ask the file\u2019s owner "
            "to make the connected Google account an editor of the folder, or turn on "
            "\u201cViewers and commenters can see who else has access\u201d in the sharing "
            "settings. Then save the folder again."
        ),
    }


def slack_channels_dropped(
    org_id: str,
    provider: str,
    new_channel_ids: list[str],
    *,
    workspace_id: str | None = None,
) -> list[str]:
    """The saved channels a Slack channel-picker PUT leaves out (adding one is not a change)."""
    existing = get_connection_config(org_id, provider, workspace_id=workspace_id) or {}
    return sorted(set(existing.get("channel_ids") or []) - set(new_channel_ids))


def purge_slack_channels(
    org_id: str, provider: str, channel_ids: list[str], *, workspace_id: str | None = None
) -> int:
    """Delete only the dropped channels' threads, now, so they are never cited again.

    A thread's id is ``<channel>:<ts>``; the kept channels' threads and their
    embeddings stay as they are.
    """
    if not channel_ids or provider not in _INDEXED_PROVIDERS:
        return 0
    store = build_vector_store()
    dropped = set(channel_ids)
    ids = [
        d.external_id
        for d in store.list_source_documents(org_id, provider, workspace_id=workspace_id)
        if d.external_id.partition(":")[0] in dropped
    ]
    return store.delete_source_documents(org_id, provider, ids, workspace_id=workspace_id)


def refresh_slack_channel_names(
    org_id: str,
    *,
    workspace_id: str | None = None,
) -> list[tuple[str, str]]:
    """API name for the Slack refresh; it lives with the Slack helpers (worker and scheduler use it)."""
    from ..sources.slack_utils import refresh_channel_names

    return refresh_channel_names(org_id, workspace_id=workspace_id)


def find_slack_channel_conflict(
    org_id: str,
    channel_ids: list[str],
    *,
    exclude_workspace_id: str | None,
) -> str | None:
    """Id of another connection already claiming one of ``channel_ids``, or ``None``.

    A channel belongs to one connection per org, else it is embedded twice and
    the answering scope is ambiguous. ``exclude_workspace_id`` is the one being
    saved, so re-saving is not a clash.
    """
    wanted = set(channel_ids)
    if not wanted:
        return None
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id::text, workspace_id::text, source_config "
            "FROM oauth_connections "
            "WHERE org_id = %s AND provider = 'slack' "
            "AND NOT (workspace_id IS NOT DISTINCT FROM %s)",
            (org_id, exclude_workspace_id),
        ).fetchall()
    for connection_id, _workspace_id, source_config in rows:
        claimed = set((source_config or {}).get("channel_ids") or [])
        if wanted & claimed:
            return connection_id
    return None


def raise_token_http(
    exc: Exception,
    *,
    org_id: str | None = None,
    provider: str | None = None,
    workspace_id: str | None = None,
) -> None:
    """Map credential failures to actionable HTTP errors, never a bare 500.

    Reauth-shaped failures are 401 ``oauth_reauth_required`` (the UI shows
    Reconnect) and set ``needs_reauth`` so it survives reload; others are 400.
    """
    auth_exc: Exception = exc
    if isinstance(exc, SourceError) and looks_like_auth_failure(exc):
        auth_exc = OAuthReauthRequiredError(
            "This connection's access has expired or been revoked; reconnect "
            "it to continue.",
            cause=exc,
        )
    if isinstance(auth_exc, OAuthReauthRequiredError):
        if org_id and provider:
            mark_needs_reauth(org_id, provider, workspace_id, str(auth_exc))
        raise HTTPException(
            status_code=401,
            detail={
                "code": "oauth_reauth_required",
                "message": str(auth_exc),
            },
        ) from exc
    if isinstance(exc, (ConfigurationError, SourceError)):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    raise exc


def note_live_success(
    org_id: str, provider: str, *, workspace_id: str | None = None
) -> None:
    """Clear sticky reauth after a successful live provider call."""
    clear_needs_reauth(org_id, provider, workspace_id=workspace_id)


# -- Linear: the teams a connection reads -----------------------------------
# Sign-in grants every team, so teams are picked here; nothing is indexed until then.


def list_linear_teams(org_id: str, *, workspace_id: str | None = None) -> list[dict]:
    """Teams this connection's token can see, for the picker."""
    from ..auth.credentials import get_live_connection_token
    from ..sources.linear import LinearAdapter

    token = get_live_connection_token(org_id, "linear", workspace_id)
    return LinearAdapter(token=token, oauth=True).list_teams()


def set_linear_teams(
    org_id: str, connection_id: str, team_ids, *, workspace_id: str | None = None,
) -> dict:
    """Save the picked teams and queue the sync.

    A dropped team's issues leave in that sync (the listing no longer has them);
    the kept teams' issues are not re-embedded. A FIRST pick still purges: older
    connections indexed every team.
    """
    from ..auth.credentials import get_live_connection_token, set_connection_config
    from ..jobs.autosync import sync_now
    from ..sources.linear import validate_linear_teams

    if not isinstance(team_ids, list) or not all(isinstance(t, str) for t in team_ids):
        raise HTTPException(status_code=400, detail="team_ids must be a list of team id strings")
    try:
        token = get_live_connection_token(org_id, "linear", workspace_id)
        config = validate_linear_teams(token, team_ids)
        old = set((get_connection_config(org_id, "linear", workspace_id=workspace_id) or {})
                  .get("team_ids") or [])
        dropped = not old or not old.issubset(config["team_ids"])
        first_pick = not old
        set_connection_config(org_id, "linear", config, workspace_id=workspace_id)
        note_live_success(org_id, "linear", workspace_id=workspace_id)
    except (ConfigurationError, SourceError, OAuthReauthRequiredError) as exc:
        raise_token_http(exc, org_id=org_id, provider="linear", workspace_id=workspace_id)
    purged = purge_provider_documents(org_id, "linear", workspace_id=workspace_id) if first_pick else 0
    sync_now(org_id, connection_id, provider="linear", workspace_id=workspace_id)
    return {
        "connection_id": connection_id,
        "provider": "linear",
        "config": config,
        "teams_changed": dropped,
        "documents_purged": purged,
    }
