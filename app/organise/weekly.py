"""The weekly run: find each company's copies, conflicting figures and replaced
versions (`detect`), and keep them as suggestions.

On only where the company's admin switched it on (an ``action_policies`` row
``organise``); a space's owner can switch it off there, never on (the same
rule as Agent mode). Run from ``jobs.worker.run_upkeep``, which every worker
calls hourly: a company is CLAIMED by one conditional UPDATE, so two workers
never run it twice in a week. Nothing in a source tool is touched.

Copies are kept only when the same people can open both (CLAUDE.md §3):
keeping one of two copies with different sharing either shows one audience the
other's copy or takes access away. A conflict or an old version needs no such
rule: nothing is merged, and a reviewer sees it only when they can open both. Personal documents never reach here (`detect.find_pairs`).
"""

from __future__ import annotations

import logging

from psycopg.types.json import Jsonb

from ..db.connection import get_connection
from . import detect

logger = logging.getLogger(__name__)

#: The ``action_policies`` row that switches the feature.
KEY = "organise"
#: Days between two runs for one company.
RUN_EVERY_DAYS = 7
#: Companies started per upkeep pass (a run reads every document vector).
ORGS_PER_PASS = 2


def claim_due(limit: int = ORGS_PER_PASS) -> list[str]:
    """Companies switched on and not run for `RUN_EVERY_DAYS`, stamped as run.

    A CTE, because ``UPDATE ... WHERE id IN (SELECT ... SKIP LOCKED LIMIT n)``
    does not bound the UPDATE.
    """
    # ponytail: stamped at the start, so a run that dies waits a week; a
    # finished_at column if a missed week ever matters.
    with get_connection() as conn:
        rows = conn.execute(
            """
            WITH due AS (
                SELECT o.id FROM organizations o
                  JOIN action_policies p ON p.org_id = o.id AND p.workspace_id IS NULL
                                        AND p.action = %s AND p.enabled
                 WHERE o.organise_ran_at IS NULL
                    OR o.organise_ran_at < now() - make_interval(days => %s)
                 ORDER BY o.organise_ran_at NULLS FIRST
                 LIMIT %s
                   FOR UPDATE OF o SKIP LOCKED
            )
            UPDATE organizations o SET organise_ran_at = now()
              FROM due WHERE o.id = due.id
            RETURNING o.id::text
            """,
            (KEY, RUN_EVERY_DAYS, limit),
        ).fetchall()
    return [r[0] for r in rows]


def spaces_off(conn, org_id: str) -> set[str]:
    """Spaces whose owner switched the feature off."""
    rows = conn.execute(
        "SELECT workspace_id::text FROM action_policies WHERE org_id = %s "
        "AND workspace_id IS NOT NULL AND action = %s AND NOT enabled",
        (org_id, KEY),
    ).fetchall()
    return {r[0] for r in rows}


def save_scope(conn, org_id: str, workspace_id: str | None, pairs: list[detect.Pair],
               truncated: bool) -> int:
    """Keep this run's copies of one scope as ``open`` suggestions.

    A dismissed or resolved pair is never reopened. An open pair this run did
    not find again is removed, unless the run stopped early (it may simply not
    have been read). Returns how many pairs were kept.
    """
    kept = [p for p in pairs if p.verdict != "related"]
    for p in kept:
        lines = None
        if p.verdict == "conflict":  # stored as [doc_a's line, doc_b's line], doc_a < doc_b
            lines = Jsonb([[x, y] if p.a.id < p.b.id else [y, x] for x, y in p.conflicts])
        conn.execute(
            """
            INSERT INTO duplicate_pairs (org_id, workspace_id, doc_a, doc_b, verdict, conflict_lines)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (org_id, doc_a, doc_b) DO UPDATE
               SET verdict = EXCLUDED.verdict, conflict_lines = EXCLUDED.conflict_lines, found_at = now()
             WHERE duplicate_pairs.status = 'open'
            """,
            (org_id, workspace_id, *sorted((p.a.id, p.b.id)), p.verdict, lines),
        )
    if not truncated:
        # now() is the transaction's start: every row refreshed above has it.
        conn.execute(
            """
            DELETE FROM duplicate_pairs
             WHERE org_id = %s AND workspace_id IS NOT DISTINCT FROM %s
               AND status = 'open' AND found_at < now()
            """,
            (org_id, workspace_id),
        )
    return len(kept)


def run_org(org_id: str) -> dict[str, int]:
    """One company: every scope, each in its own transaction."""
    with get_connection() as conn:
        off = spaces_off(conn, org_id)
        if off:
            conn.execute(
                "DELETE FROM duplicate_pairs WHERE org_id = %s AND status = 'open' "
                "AND workspace_id = ANY(%s::uuid[])",
                (org_id, list(off)),
            )
            conn.execute("DELETE FROM organise_asks WHERE org_id = %s AND workspace_id = ANY(%s::uuid[])",
                         (org_id, list(off)))
    with get_connection(org_id=org_id) as conn:
        scope_ids = [ws for ws in detect.scopes(conn, org_id) if ws not in off]
    from . import owners

    found = stopped = asked = 0
    for ws in scope_ids:
        with get_connection(org_id=org_id) as conn:
            pairs, _, truncated = detect.find_pairs(conn, org_id, ws)
            found += save_scope(conn, org_id, ws, pairs, truncated)
            stopped += truncated
        # Owners first (owners.py): who owns each flagged file, then one ask each.
        owners.backfill(org_id, ws)
        with get_connection(org_id=org_id) as conn:
            asked += owners.refresh(conn, org_id, ws)
    owners.send_digests(org_id)
    if stopped:
        logger.warning("Organise: org %s stopped early in %d scope(s) at %d documents",
                       org_id, stopped, detect.MAX_DOCS)
    return {"scopes": len(scope_ids), "pairs": found, "stopped_early": stopped, "asked": asked}


def run_due() -> int:
    """Run every claimed company. Never raises (the shared upkeep loop)."""
    try:
        org_ids = claim_due()
    except Exception:  # noqa: BLE001
        logger.exception("Organise: claim failed")
        return 0
    for org_id in org_ids:
        try:
            result = run_org(org_id)
            logger.info("Organise: org %s %s", org_id, result)
        except Exception:  # noqa: BLE001 - one company never stops the others
            logger.exception("Organise: run failed for org %s", org_id)
    return len(org_ids)
