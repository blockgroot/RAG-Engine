"""Possibly outdated: one document with no twin that nobody edits or uses.

Copies, conflicts and old versions need TWO documents. A lone "2023 Shift Plan"
has nothing to compare with, so it is flagged on its own when all hold:

- last edited in its tool `STALE_MONTHS` or more ago (age alone flags a Code of
  Conduct that is simply still right, so also:)
- no web-chat answer cited it in `UNUSED_DAYS` (``conversation_turns.cited``;
  Slack answers keep no citations, so a page used only in Slack can appear),
- Handbook has held it for `UNUSED_DAYS` (a just-connected Drive has no answers yet),
- it is in no open or decided pair (those are reviewed as pairs),
- not personal, and not marked "Still current" in the last `SNOOZE_DAYS`.

Computed when the page is read, never stored: it changes as people ask. Only
documents the reviewer can open are listed (the one visibility predicate).
"""

from __future__ import annotations

from ..db.connection import get_connection
from ..security.visibility import visibility_predicate
from ..vectorstore.base import Viewer
from .detect import PROVIDERS

STALE_MONTHS = 12
UNUSED_DAYS = 90
SNOOZE_DAYS = 365
#: Listed per page, oldest edit first; past it the page says there are more.
MAX_STALE = 25

# ponytail: the citation scan reads the org's turns of the last UNUSED_DAYS on each
# page load; an index on conversation_turns (org_id, created_at) if that grows.
_SQL = """
WITH used AS (
    SELECT DISTINCT e->>'document_id' AS id
      FROM conversation_turns t, jsonb_array_elements(t.cited) e
     WHERE t.org_id = %(org)s AND jsonb_typeof(t.cited) = 'array'
       AND t.created_at > now() - make_interval(days => %(unused)s)
)
SELECT d.id::text, d.title, d.source_provider, d.source_uri,
       d.source_last_modified, d.source_last_editor
  FROM documents d
 WHERE d.org_id = %(org)s AND d.workspace_id IS NOT DISTINCT FROM %(ws)s
   AND d.source_provider = ANY(%(providers)s)
   AND (d.doc_is_public OR cardinality(coalesce(d.doc_viewers, ARRAY[]::text[])) > 1)
   AND d.source_last_modified < now() - make_interval(months => %(months)s)
   AND d.created_at < now() - make_interval(days => %(unused)s)
   AND NOT EXISTS (SELECT 1 FROM used WHERE used.id = d.id::text)
   AND NOT EXISTS (SELECT 1 FROM duplicate_pairs p
                    WHERE p.org_id = d.org_id AND p.status <> 'dismissed'
                      AND (p.doc_a = d.id OR p.doc_b = d.id))
   AND NOT EXISTS (SELECT 1 FROM organise_still_current s
                    WHERE s.org_id = d.org_id AND s.document_id = d.id
                      AND s.decided_at > now() - make_interval(days => %(snooze)s))
   {visible} {only}
 ORDER BY d.source_last_modified, d.id
 LIMIT %(limit)s
"""


def _rows(conn, org_id: str, workspace_id: str | None, viewer: Viewer,
          only: str | None = None, limit: int = MAX_STALE + 1) -> list[tuple]:
    params = {"org": org_id, "ws": workspace_id, "providers": list(PROVIDERS),
              "months": STALE_MONTHS, "unused": UNUSED_DAYS, "snooze": SNOOZE_DAYS,
              "limit": limit, "only": only}
    visible = ""
    if not viewer.is_unrestricted:
        visible = "AND " + visibility_predicate("d", param="acl")
        params["acl"] = viewer.acl()
    sql = _SQL.format(visible=visible, only="AND d.id = %(only)s::uuid" if only else "")
    return conn.execute(sql, params).fetchall()


def listed(org_id: str, workspace_id: str | None, viewer: Viewer) -> tuple[list[dict], bool]:
    """``(documents, more)``: what the viewer may review, oldest edit first."""
    with get_connection() as conn:
        rows = _rows(conn, org_id, workspace_id, viewer)
    out = [{
        "id": r[0], "title": r[1], "provider": r[2],
        "uri": r[3] if (r[3] or "").startswith(("https://", "http://")) else None,
        "last_modified": r[4].isoformat() if r[4] else None, "last_editor": r[5],
    } for r in rows[:MAX_STALE]]
    return out, len(rows) > MAX_STALE


def is_stale(conn, org_id: str, workspace_id: str | None, doc_id: str, viewer: Viewer) -> bool:
    """The document is listed for this viewer in this scope right now."""
    return bool(_rows(conn, org_id, workspace_id, viewer, only=doc_id, limit=1))


def count(org_id: str, workspace_id: str | None) -> int:
    """For the bell (a number, never a title); 0 while Cleanup is off here."""
    from .review import switch

    if not switch(org_id, workspace_id)["enabled"]:
        return 0
    with get_connection() as conn:
        return len(_rows(conn, org_id, workspace_id, Viewer.unrestricted(), limit=MAX_STALE))


class NotStale(Exception):
    """Not a document listed here for this viewer (one answer for "not yours" and "not there")."""


def still_current(org_id: str, workspace_id: str | None, doc_id: str, viewer: Viewer,
                  user_id: str) -> None:
    """"Still current": not listed again for `SNOOZE_DAYS`, then checked afresh."""
    with get_connection() as conn:
        if not is_stale(conn, org_id, workspace_id, doc_id, viewer):
            raise NotStale(doc_id)
        conn.execute(
            """
            INSERT INTO organise_still_current (org_id, document_id, decided_by)
            VALUES (%s, %s, %s)
            ON CONFLICT (org_id, document_id)
            DO UPDATE SET decided_by = EXCLUDED.decided_by, decided_at = now()
            """,
            (org_id, doc_id, user_id),
        )
