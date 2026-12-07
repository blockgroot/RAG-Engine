"""The weekly run keeps copies as suggestions: same scope, same sharing,
never reopening "not duplicates", and once per company per week."""

from __future__ import annotations

from app.db.connection import get_connection
from app.organise import weekly
from tests.conftest import requires_db

POLICY = [
    "Employees get 21 days of paid leave per year. Leave must be approved by the manager.",
    "Unused leave up to five days carries forward. Sick leave needs no prior approval.",
]
OTHER = ["The office opens at nine in the morning. Laptops are issued on the first day."]


def _vec(axis: int) -> list[float]:
    v = [0.0] * 1024
    v[axis] = 1.0
    return v


def _doc(store, org, title, chunks, axis, *, public=True, viewers=None):
    doc = store.add_document(org, title, chunks, [_vec(axis)] * len(chunks))
    with get_connection() as conn:
        conn.execute(
            "UPDATE documents SET source_provider = 'google', doc_is_public = %s, doc_viewers = %s "
            "WHERE id = %s",
            (public, viewers, doc),
        )
    return doc


def _pairs(org):
    with get_connection() as conn:
        return {
            (str(a), str(b)): (verdict, status)
            for a, b, verdict, status in conn.execute(
                "SELECT doc_a, doc_b, verdict, status FROM duplicate_pairs WHERE org_id = %s", (org,)
            ).fetchall()
        }


@requires_db
def test_weekly_run(store, org_cleanup):
    org = store.create_organization("organise-weekly")
    org_cleanup.append(org)
    a = _doc(store, org, "Leave Policy", POLICY, 0)
    b = _doc(store, org, "Copy of Leave Policy", POLICY, 0)
    _doc(store, org, "Office basics", OTHER, 1)
    # Same words, but shared with two named people: never paired with the public copies.
    _doc(store, org, "Leave Policy (contractors)", POLICY, 0, public=False,
         viewers=["x@acme.com", "y@acme.com"])

    with get_connection() as conn:
        conn.execute(
            "INSERT INTO action_policies (org_id, action, enabled) VALUES (%s, %s, true)",
            (org, weekly.KEY),
        )

    assert org in weekly.claim_due(limit=50)
    assert org not in weekly.claim_due(limit=50)  # once a week

    weekly.run_org(org)
    key = tuple(sorted((a, b)))
    assert _pairs(org) == {key: ("duplicate", "open")}

    # "Not duplicates" stays dismissed; an open pair not found again goes.
    stale = tuple(sorted((a, _doc(store, org, "Gone", OTHER, 2))))
    with get_connection() as conn:
        conn.execute("UPDATE duplicate_pairs SET status = 'dismissed' WHERE org_id = %s", (org,))
        conn.execute(
            "INSERT INTO duplicate_pairs (org_id, doc_a, doc_b, verdict, found_at) "
            "VALUES (%s, %s, %s, 'duplicate', now() - interval '8 days')",
            (org, *stale),
        )
    weekly.run_org(org)
    assert _pairs(org) == {key: ("duplicate", "dismissed")}


@requires_db
def test_conflicts_and_old_versions_are_found(store, org_cleanup):
    org = store.create_organization("organise-weekly-findings")
    org_cleanup.append(org)
    policy = _doc(store, org, "Leave Policy", POLICY, 0)
    handbook = _doc(store, org, "Employee Handbook", [
        "Welcome aboard. Employees get 18 days of paid leave per year.",
        "The office opens at nine in the morning. Laptops are issued on the first day.",
    ], 0)
    old = _doc(store, org, "Holiday List 2024", OTHER, 3)
    new = _doc(store, org, "Holiday List 2026", ["Diwali and Holi are company holidays this year."], 4)

    weekly.run_org(org)
    assert _pairs(org) == {
        tuple(sorted((policy, handbook))): ("conflict", "open"),
        tuple(sorted((old, new))): ("outdated", "open"),
    }
