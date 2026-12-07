"""What a reviewer sees and decides: groups of copies, "not duplicates", "keep this one".

The reviewer is whoever can FIX a scope: an admin company-wide, a space's
owner in a space (`api/organise.py` checks the role). Being admin grants no
reading: a group is shown only when the reviewer can open EVERY document in
it (`security/visibility.py`, the one predicate); the others are a count,
never a title. A decision is checked the same way again before it is written.
"""

from __future__ import annotations

from ..db.connection import get_connection
from ..security.visibility import visibility_predicate
from ..vectorstore.base import Viewer
from . import detect
from .weekly import KEY

#: Open pairs read per scope; past it the page says there are more.
MAX_PAIRS = 500
#: Groups shown with their changed sentences.
MAX_GROUPS = 25
#: Documents one decision may name.
MAX_DECISION_DOCS = 50


#: A scope's rows: NULL is company-wide, and never matches a space.
SCOPE = "workspace_id IS NOT DISTINCT FROM %s"


# --- the switch ---------------------------------------------------------------


def switch(org_id: str, workspace_id: str | None) -> dict:
    """``{"enabled", "company_enabled"}``: in a space, on only when the company
    turned it on and the owner has not turned it off."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT workspace_id::text, enabled FROM action_policies WHERE org_id = %s "
            "AND action = %s AND (workspace_id IS NULL OR workspace_id = %s::uuid)",
            (org_id, KEY, workspace_id),
        ).fetchall()
    found = {r[0]: bool(r[1]) for r in rows}
    company = found.get(None, False)
    on = company if workspace_id is None else company and found.get(workspace_id) is not False
    return {"enabled": on, "company_enabled": company}


def set_switch(org_id: str, workspace_id: str | None, enabled: bool, user_id: str) -> None:
    """Turn it on or off for the company, or off/on again for one space. Turning
    it off drops the open suggestions it made there (decisions stay)."""
    conflict = (
        "ON CONFLICT (org_id, action) WHERE workspace_id IS NULL"
        if workspace_id is None
        else "ON CONFLICT (org_id, workspace_id, action) WHERE workspace_id IS NOT NULL"
    )
    with get_connection() as conn:
        conn.execute(
            f"""
            INSERT INTO action_policies (org_id, workspace_id, action, enabled, updated_by)
            VALUES (%s, %s, %s, %s, %s)
            {conflict} DO UPDATE SET enabled = EXCLUDED.enabled,
                updated_by = EXCLUDED.updated_by, updated_at = now()
            """,
            (org_id, workspace_id, KEY, enabled, user_id),
        )
        if not enabled:
            # Company off: every scope's suggestions; a space off: that space's.
            conn.execute(
                "DELETE FROM duplicate_pairs WHERE org_id = %s AND status = 'open'"
                + ("" if workspace_id is None else " AND workspace_id = %s"),
                (org_id,) if workspace_id is None else (org_id, workspace_id),
            )


# --- groups -------------------------------------------------------------------


def _union(pairs: list[tuple[str, str]]) -> list[set[str]]:
    """Documents joined by any pair, as groups (largest first)."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in pairs:
        parent[find(a)] = find(b)
    groups: dict[str, set[str]] = {}
    for x in list(parent):
        groups.setdefault(find(x), set()).add(x)
    return sorted(groups.values(), key=lambda g: (-len(g), sorted(g)))


def _open_pairs(conn, org_id: str, workspace_id: str | None) -> tuple[list[tuple[str, str, str]], bool]:
    rows = conn.execute(
        f"""
        SELECT doc_a::text, doc_b::text, verdict FROM duplicate_pairs
         WHERE org_id = %s AND {SCOPE} AND status = 'open'
         ORDER BY found_at DESC, doc_a, doc_b
         LIMIT %s
        """,
        (org_id, workspace_id, MAX_PAIRS + 1),
    ).fetchall()
    return [tuple(r) for r in rows[:MAX_PAIRS]], len(rows) > MAX_PAIRS


def open_group_count(org_id: str, workspace_id: str | None) -> int:
    """Groups waiting in a scope, for the bell (a count, never a title)."""
    with get_connection() as conn:
        pairs, _ = _open_pairs(conn, org_id, workspace_id)
    return len(_union([(a, b) for a, b, _ in pairs]))


def documents(conn, org_id: str, ids: list[str], viewer: Viewer) -> dict[str, dict]:
    """The named documents of the org, each with whether ``viewer`` may open it."""
    visible = "TRUE" if viewer.is_unrestricted else visibility_predicate("d")
    params: list = [] if viewer.is_unrestricted else [viewer.acl()]
    rows = conn.execute(
        f"""
        SELECT d.id::text, d.title, d.source_provider, d.source_uri,
               d.source_last_modified, d.source_last_editor, d.workspace_id::text,
               {visible}
          FROM documents d
         WHERE d.org_id = %s AND d.id = ANY(%s::uuid[])
        """,
        (*params, org_id, ids),
    ).fetchall()
    return {
        r[0]: {
            "id": r[0], "title": r[1], "provider": r[2],
            "uri": r[3] if (r[3] or "").startswith(("https://", "http://")) else None,
            "last_modified": r[4].isoformat() if r[4] else None,
            "last_editor": r[5], "workspace_id": r[6], "visible": bool(r[7]),
        }
        for r in rows
    }


def groups(org_id: str, workspace_id: str | None, viewer: Viewer) -> dict:
    """The scope's open groups the viewer can review, newest edit first in each.

    ``hidden``: groups holding a document the viewer cannot open (counted,
    never named). ``more``: there were more than the page shows.
    """
    with get_connection(org_id=org_id) as conn:
        pairs, more = _open_pairs(conn, org_id, workspace_id)
        all_groups = _union([(a, b) for a, b, _ in pairs])
        docs = documents(conn, org_id, sorted({x for g in all_groups for x in g}), viewer)
        shown, hidden = [], 0
        for members in all_groups:
            if not all(docs.get(d, {}).get("visible") for d in members):
                hidden += 1
                continue
            if len(shown) < MAX_GROUPS:
                shown.append(members)
            else:
                more = True
        texts = detect.load_sentences(conn, org_id, sorted({x for g in shown for x in g}))

    out = []
    for members in shown:
        ordered = sorted((docs[d] for d in members),
                         key=lambda d: d["last_modified"] or "", reverse=True)
        out.append({
            "id": ",".join(sorted(members)),
            "documents": [{k: v for k, v in d.items() if k != "visible"} for d in ordered],
            "pairs": [
                {"a": a, "b": b, "verdict": verdict,
                 "changed": [list(c) for c in detect.changed_sentences(texts.get(a, {}), texts.get(b, {}))]}
                for a, b, verdict in pairs if a in members and b in members
            ],
        })
    return {"groups": out, "hidden": hidden, "more": more,
            "decided": decided(org_id, workspace_id, viewer)}


#: How long a kept group stays on the page, to archive its copies or restore them.
DECIDED_DAYS = 30


def decided(org_id: str, workspace_id: str | None, viewer: Viewer) -> list[dict]:
    """Groups a copy was kept in, recently: the kept copy, the others, and which
    of them are archived. Only groups the viewer can open in full."""
    with get_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT doc_a::text, doc_b::text, kept_doc::text FROM duplicate_pairs
             WHERE org_id = %s AND {SCOPE} AND status = 'resolved' AND kept_doc IS NOT NULL
               AND decided_at > now() - make_interval(days => %s)
             ORDER BY decided_at DESC
             LIMIT %s
            """,
            (org_id, workspace_id, DECIDED_DAYS, MAX_PAIRS),
        ).fetchall()
        kept_of = {}
        for a, b, kept in rows:
            kept_of[a] = kept_of[b] = kept
        all_groups = _union([(a, b) for a, b, _ in rows])
        ids = sorted({x for g in all_groups for x in g})
        docs = documents(conn, org_id, ids, viewer)
        archived = {r[0]: r[1].isoformat() for r in conn.execute(
            "SELECT document_id::text, archived_at FROM archived_copies "
            "WHERE org_id = %s AND document_id = ANY(%s::uuid[])", (org_id, ids)).fetchall()}
    out = []
    for members in all_groups:
        if not all(docs.get(d, {}).get("visible") for d in members) or len(out) >= MAX_GROUPS:
            continue
        kept = kept_of[next(iter(members))]
        out.append({
            "id": ",".join(sorted(members)),
            "kept": kept,
            "documents": [
                {**{k: v for k, v in docs[d].items() if k != "visible"}, "archived_at": archived.get(d)}
                for d in sorted(members, key=lambda d: d != kept)
            ],
        })
    return out


# --- decisions ----------------------------------------------------------------


class NotReviewable(Exception):
    """The documents are not one open group the viewer may decide on."""


def check_group(conn, org_id: str, workspace_id: str | None, doc_ids: list[str], viewer: Viewer) -> None:
    if not 2 <= len(set(doc_ids)) <= MAX_DECISION_DOCS:
        raise NotReviewable("name between 2 and 50 documents")
    docs = documents(conn, org_id, doc_ids, viewer)
    if len(docs) != len(set(doc_ids)) or not all(
        d["visible"] and d["workspace_id"] == workspace_id for d in docs.values()
    ):
        raise NotReviewable("not documents of this scope you can open")


def _decide(org_id: str, workspace_id: str | None, doc_ids: list[str], viewer: Viewer,
            user_id: str, status: str, kept: str | None) -> int:
    with get_connection() as conn:
        check_group(conn, org_id, workspace_id, doc_ids, viewer)
        n = conn.execute(
            f"""
            UPDATE duplicate_pairs
               SET status = %s, kept_doc = %s, decided_by = %s, decided_at = now()
             WHERE org_id = %s AND {SCOPE} AND status = 'open'
               AND doc_a = ANY(%s::uuid[]) AND doc_b = ANY(%s::uuid[])
            """,
            (status, kept, user_id, org_id, workspace_id, doc_ids, doc_ids),
        ).rowcount
    if not n:
        raise NotReviewable("nothing open between these documents")
    return n


def dismiss(org_id: str, workspace_id: str | None, doc_ids: list[str], viewer: Viewer,
            user_id: str) -> int:
    """"Not duplicates": never suggested again."""
    return _decide(org_id, workspace_id, doc_ids, viewer, user_id, "dismissed", None)


def keep(org_id: str, workspace_id: str | None, doc_ids: list[str], kept: str, viewer: Viewer,
         user_id: str) -> int:
    """"Keep this one": recorded with who chose it. Removing the other copies is
    the owner's, in the tool, until Handbook can move them to Trash itself."""
    if kept not in doc_ids:
        raise NotReviewable("the kept document must be one of the group")
    return _decide(org_id, workspace_id, doc_ids, viewer, user_id, "resolved", kept)


# --- answers --------------------------------------------------------------------


def replaced_by(org_id: str, doc_ids: set[str]) -> dict[str, str]:
    """``{replaced copy: kept copy}`` among ``doc_ids``'s decided groups.

    Only `duplicate` pairs: in a `contained` pair the copy not kept may be the
    larger document (the handbook holding the policy), whose other pages must
    stay findable.
    """
    if not doc_ids:
        return {}
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT CASE WHEN doc_a = kept_doc THEN doc_b ELSE doc_a END::text, kept_doc::text
              FROM duplicate_pairs
             WHERE org_id = %s AND status = 'resolved' AND verdict = 'duplicate'
               AND kept_doc IS NOT NULL
               AND (doc_a = ANY(%s::uuid[]) OR doc_b = ANY(%s::uuid[]))
            """,
            (org_id, list(doc_ids), list(doc_ids)),
        ).fetchall()
    return {old: kept for old, kept in rows}
