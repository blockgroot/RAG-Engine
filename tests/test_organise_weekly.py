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


def _doc_vectors(store, org, title, chunks, vectors):
    doc = store.add_document(org, title, chunks, vectors)
    with get_connection() as conn:
        conn.execute("UPDATE documents SET source_provider = 'google', doc_is_public = true WHERE id = %s", (doc,))
    return doc


@requires_db
def test_a_shared_template_sentence_is_not_a_conflict(store, org_cleanup):
    """Referral vs Bonus: close enough to compare (three chunks alike), but the line
    with differing dates sits in chunks about different things: no conflict, no call."""
    org = store.create_organization("organise-weekly-template")
    org_cleanup.append(org)
    shared = [_vec(5)] * 3
    _doc_vectors(store, org, "Employee Referral Policy", [
        "This policy is effective from 21 January 2026 for all employees.",
        "A referral bonus is paid after the new hire completes probation.",
        "Referrals are submitted through the HR portal by the employee.",
        "Only full-time roles are eligible for a referral reward.",
    ], [_vec(6), *shared])
    _doc_vectors(store, org, "Performance Bonus Policy", [
        "This policy is effective from 5 August 2026 for all employees.",
        "The annual bonus depends on the rating given at the review.",
        "Bonuses are paid with the March salary every year.",
        "Employees on notice are not eligible for the annual bonus.",
    ], [_vec(7), *shared])

    def no_call(texts):
        raise AssertionError(f"embedded {texts}")

    with get_connection(org_id=org) as conn:
        pairs, _, _ = weekly.detect.find_pairs(conn, org, None, embedder=no_call)
    assert [p.verdict for p in pairs] == ["related"] and pairs[0].conflicts == []


@requires_db
def test_conflict_lines_are_stored_and_hidden_once_edited(store, org_cleanup):
    org = store.create_organization("organise-weekly-lines")
    org_cleanup.append(org)
    policy = _doc(store, org, "Leave Policy", POLICY, 0)
    handbook = _doc(store, org, "Employee Handbook", [
        "Welcome aboard. Employees get 18 days of paid leave per year.",
        "The office opens at nine in the morning. Laptops are issued on the first day.",
    ], 0)
    weekly.run_org(org)
    a, b = sorted((policy, handbook))
    with get_connection() as conn:
        [stored] = conn.execute("SELECT conflict_lines FROM duplicate_pairs WHERE org_id = %s", (org,)).fetchone()
    in_policy, in_handbook = ("Employees get 21 days of paid leave per year.",
                              "Employees get 18 days of paid leave per year.")
    assert stored == [[in_policy, in_handbook] if a == policy else [in_handbook, in_policy]]

    from app.organise import detect, review
    with get_connection(org_id=org) as conn:
        texts = detect.load_sentences(conn, org, [a, b])
        assert review.conflict_lines(stored, a, b, texts) == [tuple(stored[0])]
        # The handbook was fixed since the run: its old line is no longer shown.
        conn.execute("UPDATE chunks SET content = replace(content, '18 days', '21 days') "
                     "WHERE org_id = %s AND document_id = %s", (org, handbook))
        texts = detect.load_sentences(conn, org, [a, b])
    assert review.conflict_lines(stored, a, b, texts) == []
