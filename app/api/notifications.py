"""What needs the viewer's attention, in one list: broken connections, gaps,
flagged documents, their own Act sign-ins, and Ask a friend (a reply, an ask to
share, answers to review).

Scoped to what the viewer can FIX (org-wide: admins; a space: its owner), so it
leaks nothing. Derived from rows, not stored, so an item disappears once fixed.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from ..auth.credentials import list_connections, sanitize_reauth_reason
from ..config.settings import GuardSettings
from ..feedback import assign_topics_soon, list_topics
from ..feedback.topics import WINDOW_DAYS
from ..guard.flagged import MAX_LISTED, flagged_documents
from ..auth.session import SessionClaims
from ..auth.user_connections import list_user_connections
from ..jobs.autosync import SCOPE_KEYS
from ..config.settings import UpdateSettings
from ..updates import update_status
from ..workspaces.store import list_my_workspaces
from .deps import get_session

router = APIRouter(prefix="/notifications", tags=["notifications"])

#: Connectors that index nothing until a scope is picked, and the
#: `source_config` key that says so (shared with `autosync`).
_SCOPE_KEYS = SCOPE_KEYS

_PROVIDER_NAMES: dict[str, str] = {
    "google": "Google Drive",
    "slack": "Slack",
    "notion": "Notion",
    "linear": "Linear",
    "github": "GitHub",
}


def _label(provider: str) -> str:
    return _PROVIDER_NAMES.get(provider, provider.title())


def _items_in(org_id: str, workspace_id: str | None, scope: str, href: str,
              feedback_href: str) -> list[dict]:
    """Attention items for one scope the caller administers."""
    items: list[dict] = []
    for conn in list_connections(org_id, workspace_id):
        name = _label(conn.provider)
        if conn.needs_reauth:
            items.append(
                {
                    "kind": "reauth",
                    "severity": "high",
                    "provider": conn.provider,
                    "scope": scope,
                    "title": f"{name} needs reconnecting",
                    # The provider's own reason: "expired" and "revoked" need different fixes.
                    "detail": (
                        sanitize_reauth_reason(conn.provider, conn.reauth_reason)
                        if conn.reauth_reason
                        else f"Its access expired, so {scope} has stopped syncing {name}."
                    ),
                    "action": "Reconnect",
                    "href": href,
                }
            )
            continue
        key = _SCOPE_KEYS.get(conn.provider)
        if key and not (conn.source_config or {}).get(key):
            items.append(
                {
                    "kind": "scope",
                    "severity": "medium",
                    "provider": conn.provider,
                    "scope": scope,
                    "title": f"{name} is connected but indexing nothing",
                    "detail": {
                        "google": "Pick a folder so its documents can answer questions.",
                        "linear": "Pick the teams Handbook may read.",
                    }.get(conn.provider, "Pick the channels Handbook may read."),
                    "action": "Choose what to read",
                    "href": href,
                }
            )
    answers_href = feedback_href.replace("/feedback", "/answers")
    return items + _flagged_items(org_id, workspace_id, scope, href) + _review_items(
        org_id, workspace_id, scope, answers_href
    ) + _gap_items(org_id, workspace_id, scope, feedback_href) + _duplicate_items(
        org_id, workspace_id, scope, feedback_href.replace("/feedback", "/organise")
    )


def _update_items() -> list[dict]:
    """A newer version or what the last update changed, on a self-hosted copy.
    Admins only, and never fails the bell: an unreachable feed is no item.
    Cloud is kept current for its companies: nothing to tell them."""
    if UpdateSettings.from_env().deployment != "selfhosted":
        return []
    try:
        status = update_status()
    except Exception:  # noqa: BLE001 - a missing item, never a broken bell
        return []
    latest = status.latest
    if latest and status.deployment == "selfhosted":
        security = any(r.security for r in status.newer)
        return [{
            "kind": "update",
            "severity": "high" if security else "medium",
            "provider": "",
            "scope": "Company",
            "title": f"Handbook {latest.version} is available",
            "detail": (
                "It includes a security fix. Update soon."
                if security else
                (latest.notes[0] if latest.notes else f"You are on {status.current}.")
            ),
            "action": "Update" if status.can_update else "See how to update",
            "href": "/admin/updates",
        }]
    if status.whats_new:
        release = status.whats_new
        return [{
            "kind": "update",
            "severity": "medium",
            "provider": "",
            "scope": "Company",
            # Not "updated to": a fresh install is on its first version.
            "title": f"What's new in Handbook {release.version}",
            "detail": release.notes[0] if release.notes else "See what changed.",
            "action": "See what's new",
            "href": "/admin/updates",
        }]
    return []


def _act_items(org_id: str, user_id: str) -> list[dict]:
    """The caller's OWN Act sign-ins that need reconnecting. Only they can fix
    one, so everyone sees theirs, admin or not. Never fails the bell."""
    try:
        broken = [c for c in list_user_connections(org_id, user_id) if c.needs_reauth]
        if not broken:
            return []
        from ..actions.mcp_store import list_servers

        # A sign-in is to an MCP server; it is named by the server, not its id.
        names = {s.provider: s.name for s in list_servers(org_id)}
    except Exception:  # noqa: BLE001 - a missing item, never a broken bell
        return []
    return [
        {
            "kind": "reauth",
            "severity": "high",
            "provider": c.provider,
            "scope": "Agent",
            "title": f"Your {names[c.provider]} sign-in needs renewing",
            "detail": f"Agent mode can't draft or send anything in {names[c.provider]} for you until you sign in again.",
            "action": "Sign in",
            "href": "/account#act",
        }
        for c in broken if c.provider in names
    ]


def _reply_items(org_id: str, user_id: str) -> list[dict]:
    """A colleague answered the caller's Ask a friend note. Their own notes only;
    the bell drops one once opened. Never fails the bell."""
    try:
        from ..askfriend.service import reply_items

        return reply_items(org_id, user_id)
    except Exception:  # noqa: BLE001 - a missing item, never a broken bell
        return []


def _share_items(org_id: str, user_id: str) -> list[dict]:
    """A colleague asked to save the caller's answer for everyone; only they decide.
    Never fails the bell."""
    try:
        from ..askfriend.answers import waiting_on_me

        asks = waiting_on_me(org_id, user_id)
    except Exception:  # noqa: BLE001 - a missing item, never a broken bell
        return []
    return [{
        "kind": "answer", "severity": "medium", "provider": "", "scope": "Ask a friend",
        "title": f"{a['asker_name']} would like to save your answer for {a['audience']}",
        "detail": a["question"] if len(a["question"]) <= 140 else a["question"][:139] + "\u2026",
        "action": "Review", "href": f"/answers/{a['id']}",
    } for a in asks]


def _my_cleanup_items(org_id: str, user_id: str) -> list[dict]:
    """Files Cleanup asks the caller about because they own them (a count, never a
    title). Never fails the bell."""
    try:
        from ..organise.owners import waiting_count

        n = waiting_count(org_id, user_id)
    except Exception:  # noqa: BLE001 - a missing item, never a broken bell
        return []
    if not n:
        return []
    return [{
        "kind": "duplicates", "severity": "medium", "provider": "", "scope": "Your files",
        "title": f"{n} of your file{'' if n == 1 else 's'} to tidy up",
        "detail": "Copies, old versions or files nobody uses. You own them, so you decide.",
        "action": "Review", "href": "/cleanup",
    }]


def _review_items(org_id: str, workspace_id: str | None, scope: str, href: str) -> list[dict]:
    """Suggested answers waiting for the person who approves this scope. Never fails the bell."""
    try:
        from ..askfriend.answers import review_count

        waiting = review_count(org_id, workspace_id)
    except Exception:  # noqa: BLE001 - a missing item, never a broken bell
        return []
    if not waiting:
        return []
    return [{
        "kind": "answer", "severity": "medium", "provider": "", "scope": scope,
        "title": f"{waiting} suggested answer{'s' if waiting > 1 else ''} to review",
        "detail": "A colleague's answer to a question Handbook couldn't answer. Approve it and Handbook answers it next time.",
        "action": "Review", "href": href,
    }]


def _duplicate_items(org_id: str, workspace_id: str | None, scope: str, href: str) -> list[dict]:
    """Copies, conflicts and old versions waiting for a decision: a count, never a title (some
    may hold documents this reviewer cannot open). Never fails the bell."""
    try:
        from ..organise.review import open_group_count

        n = open_group_count(org_id, workspace_id)
    except Exception:  # noqa: BLE001 - a missing item, never a broken bell
        return []
    if not n:
        return []
    return [{
        "kind": "duplicates",
        "severity": "medium",
        "provider": "",
        "scope": scope,
        "title": f"{n} document{'' if n == 1 else 's'} to clean up",
        "detail": "Copies, conflicting figures or old versions, so people find the right one.",
        "action": "Review",
        "href": href,
    }]


def _gap_items(org_id: str, workspace_id: str | None, scope: str, href: str) -> list[dict]:
    """Topics enough different people could not get answered. Never fails the bell."""
    try:
        topics = [t for t in list_topics(org_id, workspace_id) if t.alerting]
    except Exception:  # noqa: BLE001 - a missing item, never a broken bell
        return []
    items = []
    for t in topics:
        wrong = t.wrong_people > t.missing_people
        people = t.wrong_people if wrong else t.missing_people
        items.append({
            "kind": "gap",
            "severity": "medium",
            "provider": "",
            "scope": scope,
            # Counts only, never who asked.
            "title": (
                f"{people} people marked answers about \u201c{t.label}\u201d wrong"
                if wrong else
                f"{people} people couldn\u2019t get an answer about \u201c{t.label}\u201d"
            ),
            "detail": (
                f"In the last {WINDOW_DAYS} days. The document behind it may be out of date."
                if wrong else
                f"In the last {WINDOW_DAYS} days. Add a document about it, or connect where it lives."
            ),
            "action": "See the questions",
            "href": f"{href}#topic-{t.id}",
        })
    return items


def _is_web(uri: str | None) -> bool:
    return bool(uri) and uri.lower().startswith(("https://", "http://"))


def _flagged_items(org_id: str, workspace_id: str | None, scope: str, href: str) -> list[dict]:
    """Documents enforce mode is leaving out of answers. Never fails the bell."""
    guard = GuardSettings.from_env()
    if guard.mode != "enforce":
        return []
    try:
        docs = flagged_documents(org_id, workspace_id, guard.threshold)
    except Exception:  # noqa: BLE001 - a missing item, never a broken bell
        return []
    items = [
        {
            "kind": "injection",
            "severity": "medium",
            "provider": provider or "",
            "scope": scope,
            # The title may be shown: the person who can fix a document can
            # already open it in the source.
            "title": f"\u201c{title}\u201d contains text that looks like instructions to an AI",
            "detail": (
                f"Handbook leaves it out of answers until it changes. Open it in "
                f"{_label(provider or '')} and remove the instruction-like or hidden text."
            ),
            # The page itself, so they land on the text to fix; http(s) only
            # (as for citations), else the Sources page.
            "action": f"Open in {_label(provider or '')}" if _is_web(uri) else "Review sources",
            "href": uri if _is_web(uri) else href,
        }
        for title, provider, uri in docs[:MAX_LISTED]
    ]
    if len(docs) > MAX_LISTED:
        items[-1]["detail"] += " More documents are affected."
    return items


@router.get("")
def list_notifications(session: SessionClaims = Depends(get_session)):
    """Everything this caller can fix or decide, highest severity first."""
    items: list[dict] = _act_items(session.org_id, session.user_id) + _reply_items(
        session.org_id, session.user_id) + _share_items(session.org_id, session.user_id) + _my_cleanup_items(
        session.org_id, session.user_id)
    owned =[s for s in list_my_workspaces(session.org_id, session.user_id) if s.role == "owner"]
    if session.role == "admin" or owned:
        assign_topics_soon(session.org_id)
    if session.role == "admin":
        items += _update_items()
        items += _items_in(session.org_id, None, "Company", "/admin/connections", "/admin/feedback")
    # A member cannot reconnect a space's sources (the space page disables
    # every control for them), so telling them one is broken is noise.
    for space in owned:
        href = f"/workspaces/{space.id}"
        items += _items_in(session.org_id, space.id, space.name, href, f"{href}/feedback")
    items.sort(key=lambda i: 0 if i["severity"] == "high" else 1)
    return {"items": items, "count": len(items)}
