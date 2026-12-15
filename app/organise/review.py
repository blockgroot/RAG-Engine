"""What a reviewer sees and decides: groups of copies ("keep this one", "not the
same"), conflicting figures ("not a conflict"; fixed in the tool) and old versions
("mark outdated" keeps the newer one, "still current").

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
#: Verdicts that are copies of one document (grouped); the others are pairs.
COPIES = ("duplicate", "contained")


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
    it off drops the open suggestions it made there (decisions stay); turning
    it on makes the company due for a check at the next upkeep."""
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
            conn.execute(  # nothing left to ask its owners about there
                "DELETE FROM organise_asks WHERE org_id = %s"
                + ("" if workspace_id is None else " AND workspace_id = %s"),
                (org_id,) if workspace_id is None else (org_id, workspace_id),
            )
        else:
            # On (again): check at the next upkeep, not up to a week after the
            # last run, or the page says "nothing found" while it waits.
            conn.execute("UPDATE organizations SET organise_ran_at = NULL WHERE id = %s", (org_id,))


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


def _open_pairs(conn, org_id: str, workspace_id: str | None,
                verdicts: tuple[str, ...] = COPIES,
                only: set[str] | None = None) -> tuple[list[tuple[str, str, str]], bool]:
    """``only``: pairs of these documents alone (one owner's files), read before the cap."""
    narrow = "AND doc_a = ANY(%s::uuid[]) AND doc_b = ANY(%s::uuid[])" if only is not None else ""
    rows = conn.execute(
        f"""
        SELECT doc_a::text, doc_b::text, verdict FROM duplicate_pairs
         WHERE org_id = %s AND {SCOPE} AND status = 'open' AND verdict = ANY(%s) {narrow}
         ORDER BY found_at DESC, doc_a, doc_b
         LIMIT %s
        """,
        (org_id, workspace_id, list(verdicts),
         *((sorted(only), sorted(only)) if only is not None else ()), MAX_PAIRS + 1),
    ).fetchall()
    return [tuple(r) for r in rows[:MAX_PAIRS]], len(rows) > MAX_PAIRS


def stored_lines(conn, org_id: str, pairs: list[tuple[str, str]]) -> dict[tuple[str, str], list | None]:
    """``conflict_lines`` of these pairs (``doc_a < doc_b``), as the weekly run judged them."""
    if not pairs:
        return {}
    rows = conn.execute(
        """
        SELECT doc_a::text, doc_b::text, conflict_lines FROM duplicate_pairs
         WHERE org_id = %s AND (doc_a, doc_b) IN (SELECT * FROM unnest(%s::uuid[], %s::uuid[]))
        """,
        (org_id, [a for a, _ in pairs], [b for _, b in pairs]),
    ).fetchall()
    return {(a, b): lines for a, b, lines in rows}


def conflict_lines(stored: list | None, a: str, b: str,
                   texts: dict[str, dict[str, str]]) -> list[tuple[str, str]]:
    """A conflict's lines ``(in a, in b)``, ``a < b``: those the weekly run kept that
    both documents still say (one edited since is not shown); a row from before
    the stored lines is worked out on the words as it was."""
    sa, sb = texts.get(a, {}), texts.get(b, {})
    if stored is None:
        return detect.number_conflicts(sa, sb)
    in_a, in_b = set(sa.values()), set(sb.values())
    return [(x, y) for x, y in stored if x in in_a and y in in_b]


def _not_replaced(org_id: str, pairs: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """Conflicts and old versions whose documents are both still in use. A
    reviewer who kept one copy has one conflict left, not one per copy: the
    replaced copy no longer answers, and goes when they remove it."""
    gone = replaced_by(org_id, {x for a, b, _ in pairs for x in (a, b)})
    return [p for p in pairs if p[0] not in gone and p[1] not in gone]


def open_group_count(org_id: str, workspace_id: str | None) -> int:
    """Items waiting in a scope for its reviewer, for the bell (a count, never a
    title): groups of copies, plus each conflict, old version and possibly
    outdated file. Not an item still waiting on its owner (``owners.py``)."""
    from . import owners, stale

    with get_connection() as conn:
        pairs, _ = _open_pairs(conn, org_id, workspace_id)
        others, _ = _open_pairs(conn, org_id, workspace_id, ("conflict", "outdated"))
        lone = (stale._rows(conn, org_id, workspace_id, Viewer.unrestricted(), limit=stale.MAX_STALE)
                if switch(org_id, workspace_id)["enabled"] else [])
    others = _not_replaced(org_id, others)
    items = (_union([(a, b) for a, b, _ in pairs])
             + [{a, b} for a, b, v in others if v == "outdated"] + [{r[0]} for r in lone])
    return owners.admin_items(org_id, items, [{a, b} for a, b, v in others if v == "conflict"])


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


def groups(org_id: str, workspace_id: str | None, viewer: Viewer, only: set[str] | None = None) -> dict:
    """The scope's open groups the viewer can review, newest edit first in each.

    ``hidden``: groups holding a document the viewer cannot open (counted,
    never named). ``more``: there were more than the page shows.
    """
    with get_connection(org_id=org_id) as conn:
        pairs, more = _open_pairs(conn, org_id, workspace_id, only=only)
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
    found = findings(org_id, workspace_id, viewer, only)
    return {"groups": out, "hidden": hidden + found.pop("hidden"), "more": more or found.pop("more"),
            **found, "decided": decided(org_id, workspace_id, viewer)}


def findings(org_id: str, workspace_id: str | None, viewer: Viewer, only: set[str] | None = None) -> dict:
    """Open conflicts and old versions the viewer can open both sides of.

    A conflict is checked again on the documents' CURRENT text: once one side
    is fixed in its tool and synced, it is no longer shown (the weekly run then
    removes it). An old version is ``[older, newer]`` by the titles' years, else
    (found by its text, `detect.edited_version`) by the last edit, with the
    sentences that changed (``changes``: ``[old, new]``).
    """
    with get_connection(org_id=org_id) as conn:
        pairs, more = _open_pairs(conn, org_id, workspace_id,
                                  ("conflict", "outdated"), only)
    pairs = _not_replaced(org_id, pairs)
    with get_connection(org_id=org_id) as conn:
        docs = documents(conn, org_id, sorted({x for a, b, _ in pairs for x in (a, b)}), viewer)
        visible = [p for p in pairs if docs.get(p[0], {}).get("visible") and docs.get(p[1], {}).get("visible")]
        texts = detect.load_sentences(conn, org_id, sorted({x for a, b, _ in visible for x in (a, b)}))
        stored = stored_lines(conn, org_id, [(a, b) for a, b, v in visible if v == "conflict"])
    shown = lambda d: {k: v for k, v in docs[d].items() if k != "visible"}  # noqa: E731
    conflicts, outdated = [], []
    for a, b, verdict in visible:
        if verdict == "conflict":
            lines = conflict_lines(stored.get((a, b)), a, b, texts)
            if lines and len(conflicts) < MAX_GROUPS:
                conflicts.append({"id": f"{a},{b}", "documents": [shown(a), shown(b)],
                                  "conflicts": [list(line) for line in lines]})
            continue
        old_new = _older_first(a, b, docs)
        if old_new and len(outdated) < MAX_GROUPS:
            old, new = old_new
            changes = detect.changed_sentences(texts.get(old, {}), texts.get(new, {}))
            outdated.append({"id": f"{a},{b}", "documents": [shown(old), shown(new)],
                             "changes": [list(c) for c in changes]})
    return {"conflicts": conflicts, "outdated": outdated,
            "hidden": len(pairs) - len(visible), "more": more}


def _older_first(a: str, b: str, docs: dict) -> tuple[str, str] | None:
    """``(older, newer)``: by the titles' years or versions when both have one,
    else by the last edit. None when neither tells (not shown)."""
    va, vb = (detect.title_version(docs[d]["title"] or "") for d in (a, b))
    if va and vb and va[1] != vb[1]:
        return (a, b) if va[1] < vb[1] else (b, a)
    ma, mb = docs[a]["last_modified"], docs[b]["last_modified"]
    if ma and mb and ma != mb:
        return (a, b) if ma < mb else (b, a)
    return None


#: How long a kept group stays on the page, a list of what to remove in the tools.
DECIDED_DAYS = 30


def decided(org_id: str, workspace_id: str | None, viewer: Viewer) -> list[dict]:
    """Groups a copy was kept in, recently (an old version marked outdated is
    kept like a copy: the newer one is kept): the kept copy first, then the
    others, for the reviewer to remove in their tool. Only groups the viewer
    can open in full."""
    with get_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT doc_a::text, doc_b::text, kept_doc::text, verdict FROM duplicate_pairs
             WHERE org_id = %s AND {SCOPE} AND status = 'resolved' AND kept_doc IS NOT NULL
               AND decided_at > now() - make_interval(days => %s)
             ORDER BY decided_at DESC
             LIMIT %s
            """,
            (org_id, workspace_id, DECIDED_DAYS, MAX_PAIRS),
        ).fetchall()
        kept_of, outdated = {}, set()
        for a, b, kept, verdict in rows:
            kept_of[a] = kept_of[b] = kept
            if verdict == "outdated":
                outdated |= {a, b}
        all_groups = _union([(a, b) for a, b, _, _ in rows])
        ids = sorted({x for g in all_groups for x in g})
        docs = documents(conn, org_id, ids, viewer)
    out = []
    for members in all_groups:
        if not all(docs.get(d, {}).get("visible") for d in members) or len(out) >= MAX_GROUPS:
            continue
        kept = kept_of[next(iter(members))]
        out.append({
            "id": ",".join(sorted(members)),
            "kept": kept,
            "outdated": bool(members & outdated),
            "documents": [
                {k: v for k, v in docs[d].items() if k != "visible"}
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
    # A conflict is only dismissed: nothing is "kept" between two different documents.
    verdicts = [*COPIES, "outdated"] if kept else [*COPIES, "outdated", "conflict"]
    with get_connection() as conn:
        check_group(conn, org_id, workspace_id, doc_ids, viewer)
        n = conn.execute(
            f"""
            UPDATE duplicate_pairs
               SET status = %s, kept_doc = %s, decided_by = %s, decided_at = now()
             WHERE org_id = %s AND {SCOPE} AND status = 'open'
               AND doc_a = ANY(%s::uuid[]) AND doc_b = ANY(%s::uuid[]) AND verdict = ANY(%s)
            """,
            (status, kept, user_id, org_id, workspace_id, doc_ids, doc_ids, verdicts),
        ).rowcount
    if not n:
        raise NotReviewable("nothing open between these documents")
    return n


def dismiss(org_id: str, workspace_id: str | None, doc_ids: list[str], viewer: Viewer,
            user_id: str) -> int:
    """"Not the same" / "not a conflict" / "still current": never suggested again."""
    return _decide(org_id, workspace_id, doc_ids, viewer, user_id, "dismissed", None)


def keep(org_id: str, workspace_id: str | None, doc_ids: list[str], kept: str, viewer: Viewer,
         user_id: str) -> int:
    """"Keep this one": recorded with who chose it. The other copies stay in
    their tool unless the reviewer then says Yes to moving each to Trash
    (``remove.py``)."""
    if kept not in doc_ids:
        raise NotReviewable("the kept document must be one of the group")
    return _decide(org_id, workspace_id, doc_ids, viewer, user_id, "resolved", kept)


# --- answers --------------------------------------------------------------------


def replaced_by(org_id: str, doc_ids: set[str]) -> dict[str, str]:
    """``{replaced copy: kept copy}`` among ``doc_ids``'s decided groups.

    `duplicate` pairs and old versions marked outdated. Not `contained`: the
    copy not kept may be the larger document (the handbook holding the policy),
    whose other pages must stay findable.
    """
    if not doc_ids:
        return {}
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT CASE WHEN doc_a = kept_doc THEN doc_b ELSE doc_a END::text, kept_doc::text
              FROM duplicate_pairs
             WHERE org_id = %s AND status = 'resolved' AND verdict IN ('duplicate', 'outdated')
               AND kept_doc IS NOT NULL
               AND (doc_a = ANY(%s::uuid[]) OR doc_b = ANY(%s::uuid[]))
            """,
            (org_id, list(doc_ids), list(doc_ids)),
        ).fetchall()
    return {old: kept for old, kept in rows}
