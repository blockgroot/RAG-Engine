"""Cleanup asks a file's OWNER first; the admin decides when no owner can.

Why (docs/cleanup-issues.md): in Drive usually only the owner can move a file to
Trash, and they know their own file best. An item (a group of copies, an old
version, a possibly outdated file) is the owner's when every file in it has the
SAME owner (Drive: the file's owner; Notion: the page's creator) who is a member
of that scope. Otherwise (the owner left or isn't on Handbook, a shared drive,
owners differ) the admin, or the space's owner, decides as before.

A conflict between two owners' files is NOT decided by either: each is told that
a colleague's file says something different, sees only their OWN file and lines,
and is asked to talk to them (the other file is never shown or named). The
admin decides it if it is still open after `ESCALATE_DAYS`, or at any time. An owner who hasn't decided in `ESCALATE_DAYS` is the admin's too; the
admin may act on any item at any time.

The weekly run keeps the asks (``organise_asks``) and emails each owner one
digest of the new ones. A file the reviewer removes from Handbook only (it stays
in its tool) is kept in ``organise_removed``, and sync skips it.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import httpx
from psycopg.types.json import Jsonb

from ..db.connection import get_connection
from ..sources.meta import person
from ..vectorstore.base import Viewer
from . import review, stale

logger = logging.getLogger(__name__)

ESCALATE_DAYS = 14
#: Drive files whose owner is looked up per weekly run (stored before owners were).
BACKFILL_PER_RUN = 200
#: Files one owner's page lists.
MAX_MINE = 50
#: Recently removed-from-Handbook files listed for undo.
MAX_REMOVED = 50
#: The role in ``documents.source_meta.people`` that owns a document, per tool.
_OWNER_ROLE = {"google": "owner", "notion": "creator"}
_FILES = "https://www.googleapis.com/drive/v3/files"
_OWNER_FIELDS = "owners(displayName,emailAddress,permissionId)"


class NotYours(Exception):
    """Not files waiting on this person (one answer for "not yours" and "not there")."""


# --- who owns what -------------------------------------------------------------------


def owner_email(provider: str | None, meta: dict | None) -> str | None:
    role = _OWNER_ROLE.get(provider or "")
    for p in (meta or {}).get("people") or []:
        if role and p.get("role") == role and p.get("email"):
            return p["email"].lower()
    return None


def _owner_emails(conn, org_id: str, doc_ids: list[str]) -> dict[str, str | None]:
    rows = conn.execute(
        "SELECT id::text, source_provider, source_meta FROM documents WHERE org_id = %s AND id = ANY(%s::uuid[])",
        (org_id, doc_ids),
    ).fetchall()
    return {r[0]: owner_email(r[1], r[2]) for r in rows}


def _members(conn, org_id: str, workspace_id: str | None, emails: set[str]) -> dict[str, str]:
    """``{email: user id}`` of the members who can see this scope.

    ponytail: matches the sign-in email only, not a prior address (aliases); an
    owner who changed email falls to the admin.
    """
    if not emails:
        return {}
    sql = "SELECT lower(u.email), u.id::text FROM users u WHERE u.org_id = %s AND lower(u.email) = ANY(%s)"
    params: list = [org_id, sorted(emails)]
    if workspace_id is not None:
        sql += " AND EXISTS (SELECT 1 FROM workspace_members m WHERE m.workspace_id = %s AND m.user_id = u.id)"
        params.append(workspace_id)
    return dict(conn.execute(sql, params).fetchall())


def _items(conn, org_id: str, workspace_id: str | None) -> list[set[str]]:
    """The scope's open items an owner may decide: groups of copies, old versions,
    possibly outdated files. Conflicts are `_conflicts` (each side its own owner)."""
    copies, _ = review._open_pairs(conn, org_id, workspace_id)
    outdated, _ = review._open_pairs(conn, org_id, workspace_id, ("outdated",))
    lone = stale._rows(conn, org_id, workspace_id, Viewer.unrestricted(), limit=review.MAX_PAIRS)
    items = review._union([(a, b) for a, b, _ in copies])
    items += [{a, b} for a, b, _ in review._not_replaced(org_id, outdated)]
    items += [{r[0]} for r in lone]
    return items


def _conflicts(conn, org_id: str, workspace_id: str | None) -> list[tuple[str, str, str]]:
    pairs, _ = review._open_pairs(conn, org_id, workspace_id, ("conflict",))
    return review._not_replaced(org_id, pairs)


# --- the weekly run ------------------------------------------------------------------


def backfill(org_id: str, workspace_id: str | None) -> int:
    """Look up the Drive owner of flagged files stored before owners were (a sync
    reads it only when a file changes, and an old file never does). Bounded; a
    file Drive won't answer for is tried again next week."""
    with get_connection(org_id=org_id) as conn:
        ids = sorted({d for item in _items(conn, org_id, workspace_id) for d in item})
        rows = conn.execute(
            """
            SELECT id::text, source_external_id, source_meta FROM documents
             WHERE org_id = %s AND id = ANY(%s::uuid[]) AND source_provider = 'google'
               AND source_external_id IS NOT NULL
               AND NOT coalesce((source_meta->>'owners_read')::boolean, false)
               AND NOT coalesce(source_meta->'people', '[]'::jsonb) @> '[{"role": "owner"}]'
             LIMIT %s
            """,
            (org_id, ids, BACKFILL_PER_RUN),
        ).fetchall()
    if not rows:
        return 0
    from ..auth.credentials import get_live_connection_token

    try:
        token = get_live_connection_token(org_id, "google", workspace_id=workspace_id)
    except Exception as exc:  # noqa: BLE001 - no connection here: the admin decides
        logger.info("Cleanup: no Drive token to read owners (org %s): %s", org_id, exc)
        return 0
    done = 0
    for doc_id, file_id, meta in rows:
        try:
            r = httpx.get(f"{_FILES}/{file_id}", timeout=20.0,
                          params={"fields": _OWNER_FIELDS, "supportsAllDrives": "true"},
                          headers={"Authorization": f"Bearer {token}"})
            r.raise_for_status()
        except httpx.HTTPError as exc:
            logger.info("Cleanup: Drive owner read failed (org %s): %s", org_id, exc)
            continue
        owners = [person("google", role="owner", external_id=o.get("permissionId"),
                         email=o.get("emailAddress"), name=o.get("displayName"))
                  for o in r.json().get("owners") or []]
        meta = dict(meta or {})
        meta["people"] = list(meta.get("people") or []) + [o for o in owners if o]
        meta["owners_read"] = True  # a shared drive's file has none: don't ask weekly
        with get_connection() as conn:
            conn.execute("UPDATE documents SET source_meta = %s WHERE org_id = %s AND id = %s",
                         (Jsonb(meta), org_id, doc_id))
        done += 1
    return done


def refresh(conn, org_id: str, workspace_id: str | None) -> int:
    """Ask each item's owner (when it has one); drop asks no longer open here.
    ``asked_at`` is kept while the owner stays the same. Returns the files asked."""
    items = _items(conn, org_id, workspace_id)
    emails = _owner_emails(conn, org_id, sorted({d for item in items for d in item}))
    members = _members(conn, org_id, workspace_id, {e for e in emails.values() if e})
    asks: dict[str, str] = {}
    for item in items:
        owners = {members.get(emails.get(d) or "") for d in item}
        if len(owners) == 1 and None not in owners:
            asks.update(dict.fromkeys(item, owners.pop()))
    # A conflict: each side's owner is told about their own file, when BOTH sides
    # have an owner here (else no one can be pointed to: the admin decides).
    conflicts = _conflicts(conn, org_id, workspace_id)
    emails.update(_owner_emails(conn, org_id, sorted({d for a, b, _ in conflicts for d in (a, b)})))
    members.update(_members(conn, org_id, workspace_id, {e for e in emails.values() if e} - set(members)))
    for a, b, _ in conflicts:
        oa, ob = (members.get(emails.get(d) or "") for d in (a, b))
        if oa and ob:
            asks.update({a: oa, b: ob})
    for doc_id, owner_id in asks.items():
        conn.execute(
            """
            INSERT INTO organise_asks (org_id, workspace_id, document_id, owner_id)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (org_id, document_id) DO UPDATE
               SET owner_id = EXCLUDED.owner_id, asked_at = now(), emailed_at = NULL
             WHERE organise_asks.owner_id <> EXCLUDED.owner_id
            """,
            (org_id, workspace_id, doc_id, owner_id),
        )
    conn.execute(
        "DELETE FROM organise_asks WHERE org_id = %s AND workspace_id IS NOT DISTINCT FROM %s"
        " AND NOT (document_id = ANY(%s::uuid[]))",
        (org_id, workspace_id, list(asks)),
    )
    return len(asks)


def _link() -> str:
    from ..config.settings import ApiSettings

    return f"{(ApiSettings.from_env().frontend_url or '').rstrip('/')}/cleanup"


def send_digests(org_id: str) -> int:
    """One email per owner with new asks: a count and a button, never titles.
    A failed send stays un-emailed and is tried at the next run."""
    from ..auth.email import send_cleanup_digest_email
    from ..core.exceptions import ConfigurationError, ProviderError

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT a.owner_id::text, u.email, count(*) FROM organise_asks a
              JOIN users u ON u.id = a.owner_id
             WHERE a.org_id = %s AND a.emailed_at IS NULL
             GROUP BY 1, 2
            """,
            (org_id,),
        ).fetchall()
    sent = 0
    for owner_id, email, n in rows:
        try:
            send_cleanup_digest_email(email, n, _link())
        except (ConfigurationError, ProviderError) as exc:
            logger.warning("Cleanup digest failed (org %s): %s", org_id, exc)
            continue
        with get_connection() as conn:
            conn.execute("UPDATE organise_asks SET emailed_at = now() WHERE org_id = %s"
                         " AND owner_id = %s AND emailed_at IS NULL", (org_id, owner_id))
        sent += 1
    return sent


# --- what the admin sees -------------------------------------------------------------


def _asks(conn, org_id: str, doc_ids: list[str]) -> dict[str, tuple[str, str, datetime]]:
    """``{document: (owner id, owner email, asked_at)}``."""
    if not doc_ids:
        return {}
    rows = conn.execute(
        """
        SELECT a.document_id::text, a.owner_id::text, u.email, a.asked_at
          FROM organise_asks a JOIN users u ON u.id = a.owner_id
         WHERE a.org_id = %s AND a.document_id = ANY(%s::uuid[])
        """,
        (org_id, doc_ids),
    ).fetchall()
    return {r[0]: (r[1], r[2], r[3]) for r in rows}


def _waiting(asks: dict, item: set[str] | list[str], conflict: bool = False) -> dict | None:
    """The owner an item waits on, or None (it is the admin's). A conflict may
    wait on two owners (``both``), each told about their own side."""
    found = {asks.get(d) and asks[d][0] for d in item}
    if None in found or len(found) != 1 and not (conflict and len(found) == 2):
        return None
    since = min(asks[d][2] for d in item)
    escalated = since < datetime.now(timezone.utc) - timedelta(days=ESCALATE_DAYS)
    return {"owner": " and ".join(sorted({asks[d][1] for d in item})), "both": len(found) == 2,
            "since": since.isoformat(), "escalated": escalated}


def annotate(org_id: str, page: dict) -> dict:
    """Mark each item that waits on its owner: ``waiting`` {owner, since, escalated}."""
    lists = [(g, [d["id"] for d in g["documents"]]) for g in page.get("groups", []) + page.get("outdated", [])]
    lists += [(d, [d["id"]]) for d in page.get("stale", [])]
    pairs = [(c, [d["id"] for d in c["documents"]]) for c in page.get("conflicts", [])]
    with get_connection() as conn:
        asks = _asks(conn, org_id, sorted({d for _, ids in lists + pairs for d in ids}))
    for item, ids in lists:
        item["waiting"] = _waiting(asks, ids)
    for item, ids in pairs:
        item["waiting"] = _waiting(asks, ids, conflict=True)
    return page


def admin_items(org_id: str, items: list[set[str]], conflicts: list[set[str]] = ()) -> int:
    """How many items the admin is notified about: no owner, or the owner is past
    `ESCALATE_DAYS` (for the bell; the page lists every item)."""
    with get_connection() as conn:
        asks = _asks(conn, org_id, sorted({d for item in [*items, *conflicts] for d in item}))
    mine = lambda i, c: (w := _waiting(asks, i, c)) and not w["escalated"]  # noqa: E731
    return sum(not mine(i, False) for i in items) + sum(not mine(i, True) for i in conflicts)


# --- what the owner sees and decides -------------------------------------------------


def mine(org_id: str, user_id: str, viewer: Viewer) -> dict:
    """The items waiting on this person, in every scope they belong to, each with
    its ``workspace_id``. Re-checked: still open, and theirs to open."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT document_id::text, workspace_id::text FROM organise_asks"
            " WHERE org_id = %s AND owner_id = %s ORDER BY asked_at LIMIT %s",
            (org_id, user_id, MAX_MINE),
        ).fetchall()
    by_scope: dict[str | None, set[str]] = {}
    for doc_id, ws in rows:
        by_scope.setdefault(ws, set()).add(doc_id)
    out: dict = {"groups": [], "conflicts": [], "outdated": [], "stale": [], "notices": []}
    for ws, docs in by_scope.items():
        if not review.switch(org_id, ws)["enabled"]:
            continue
        page = review.groups(org_id, ws, viewer, only=docs)
        for key in ("groups", "conflicts", "outdated"):
            out[key] += [{**item, "workspace_id": ws} for item in page[key]
                         if {d["id"] for d in item["documents"]} <= docs]
        with get_connection() as conn:
            lone = [d for d in sorted(docs) if stale.is_stale(conn, org_id, ws, d, viewer)]
            out["stale"] += [{**doc, "workspace_id": ws} for doc in
                             review.documents(conn, org_id, lone, viewer).values() if doc.pop("visible")]
        out["notices"] += [{**n, "workspace_id": ws} for n in _notices(org_id, ws, user_id, docs, viewer)]
    return out


def _notices(org_id: str, workspace_id: str | None, user_id: str, docs: set[str],
             viewer: Viewer) -> list[dict]:
    """This person's files that disagree with a COLLEAGUE's: their own file and
    lines only, and who to talk to. The other file is never shown or named (they
    may not be able to open it). Re-checked on the current text."""
    from . import detect

    with get_connection(org_id=org_id) as conn:
        pairs = [(a, b) for a, b, _ in _conflicts(conn, org_id, workspace_id) if (a in docs) != (b in docs)]
        if not pairs:
            return []
        others = {b if a in docs else a for a, b in pairs}
        asks = _asks(conn, org_id, sorted(others))
        names = dict(conn.execute(
            "SELECT id::text, coalesce(nullif(display_name, ''), email) FROM users WHERE org_id = %s"
            " AND id = ANY(%s::uuid[])", (org_id, sorted({v[0] for v in asks.values()}))).fetchall())
        own = review.documents(conn, org_id, sorted(docs), viewer)
        texts = detect.load_sentences(conn, org_id, sorted({d for p in pairs for d in p}))
        stored = review.stored_lines(conn, org_id, pairs)
    out = []
    for a, b in pairs:
        mine_, other = (a, b) if a in docs else (b, a)
        doc, ask = own.get(mine_), asks.get(other)
        if not doc or not doc.pop("visible", False) or not ask or ask[0] == user_id:
            continue
        lines = review.conflict_lines(stored.get((a, b)), a, b, texts)
        lines = [(x if mine_ == a else y, None) for x, y in lines]
        if lines:
            # The id names their own file only: the other one's id is not sent either.
            out.append({"id": f"{mine_}:{len(out)}", "document": doc, "lines": [x for x, _ in lines],
                        "colleague": names.get(ask[0]) or ask[1]})
    return out


def waiting_count(org_id: str, user_id: str) -> int:
    """For the owner's bell: files waiting on them where Cleanup is on."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT workspace_id::text, count(*) FROM organise_asks WHERE org_id = %s AND owner_id = %s GROUP BY 1",
            (org_id, user_id),
        ).fetchall()
    return sum(n for ws, n in rows if review.switch(org_id, ws)["enabled"])


def scope_of(org_id: str, user_id: str, doc_ids: list[str]) -> str | None:
    """The scope the named files wait on this person in. ``NotYours`` unless every
    one does, in one scope (the scope comes from the ask, never the request)."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT workspace_id::text FROM organise_asks WHERE org_id = %s AND owner_id = %s"
            " AND document_id = ANY(%s::uuid[])",
            (org_id, user_id, doc_ids),
        ).fetchall()
        n = conn.execute(
            "SELECT count(*) FROM organise_asks WHERE org_id = %s AND owner_id = %s"
            " AND document_id = ANY(%s::uuid[])",
            (org_id, user_id, doc_ids),
        ).fetchone()[0]
    if len(rows) != 1 or n != len(set(doc_ids)):
        raise NotYours("not files waiting on you")
    return rows[0][0]


#: ``replaced_by_owner``: no such decision (``None`` is the company-wide scope).
NONE = object()


def replaced_by_owner(org_id: str, user_id: str, doc_id: str):
    """The scope of a copy this person replaced by their own Keep (its ask is gone
    once decided, but they still move it to Trash), else ``NONE``."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT workspace_id::text FROM duplicate_pairs
             WHERE org_id = %s AND (doc_a = %s OR doc_b = %s) AND status = 'resolved'
               AND kept_doc IS NOT NULL AND kept_doc <> %s AND decided_by = %s
             LIMIT 1
            """,
            (org_id, doc_id, doc_id, doc_id, user_id),
        ).fetchone()
    return row[0] if row else NONE


def done(org_id: str, doc_ids: list[str]) -> None:
    """Decided (by the owner or the admin): no longer waiting on anyone."""
    with get_connection() as conn:
        conn.execute("DELETE FROM organise_asks WHERE org_id = %s AND document_id = ANY(%s::uuid[])",
                     (org_id, doc_ids))


# --- removed from Handbook only ------------------------------------------------------


def remove_from_handbook(org_id: str, workspace_id: str | None, doc_id: str, viewer: Viewer,
                         user_id: str) -> dict:
    """Forget a file Handbook can't trash (its owner can): its rows, chunks and
    embeddings go now, it stays in its tool, and sync skips it until restored."""
    from . import remove
    from ..vectorstore import build_vector_store

    with get_connection() as conn:
        doc = remove._check(conn, org_id, workspace_id, doc_id, viewer)
        provider, external_id = conn.execute(
            "SELECT source_provider, source_external_id FROM documents WHERE org_id = %s AND id = %s",
            (org_id, doc_id),
        ).fetchone()
        if not external_id:
            raise review.NotReviewable("no file in a tool to skip")
        conn.execute(
            """
            INSERT INTO organise_removed (org_id, workspace_id, provider, external_id, title, removed_by)
            VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
            """,
            (org_id, workspace_id, provider, external_id, doc["title"], user_id),
        )
    build_vector_store().delete_source_documents(org_id, provider, [external_id], workspace_id)
    logger.info("Cleanup: removed a document from Handbook only (org %s)", org_id)
    return {"removed": True, "title": doc["title"]}


def removed_ids(org_id: str, provider: str, workspace_id: str | None) -> set[str]:
    """External ids sync must skip in this scope."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT external_id FROM organise_removed WHERE org_id = %s AND provider = %s"
            " AND workspace_id IS NOT DISTINCT FROM %s",
            (org_id, provider, workspace_id),
        ).fetchall()
    return {r[0] for r in rows}


def removed(org_id: str, workspace_id: str | None) -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT provider, external_id, title, removed_at FROM organise_removed
             WHERE org_id = %s AND workspace_id IS NOT DISTINCT FROM %s
             ORDER BY removed_at DESC LIMIT %s
            """,
            (org_id, workspace_id, MAX_REMOVED),
        ).fetchall()
    return [{"provider": r[0], "external_id": r[1], "title": r[2], "removed_at": r[3].isoformat()}
            for r in rows]


def restore(org_id: str, workspace_id: str | None, provider: str, external_id: str) -> bool:
    """Undo: the next sync brings the file back."""
    with get_connection() as conn:
        return conn.execute(
            "DELETE FROM organise_removed WHERE org_id = %s AND workspace_id IS NOT DISTINCT FROM %s"
            " AND provider = %s AND external_id = %s",
            (org_id, workspace_id, provider, external_id),
        ).rowcount > 0
