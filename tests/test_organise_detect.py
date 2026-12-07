"""Duplicate detection: decided on the document's own words, never on embeddings."""

from __future__ import annotations

import numpy as np

from app.organise import detect
from app.organise.detect import Doc

POLICY = (
    "Employees get 21 days of paid leave per year. "
    "Leave must be approved by the reporting manager. "
    "Unused leave up to five days carries forward to the next year. "
    "Sick leave of up to twelve days needs no prior approval."
)


def test_ingest_additions_are_removed():
    stored = (
        "This section of the HR policy covers annual leave.\n\n"
        "Possible questions this answers:\nHow many leave days do I get?\nWho approves leave?\n\n"
        "Employees get 21 days of paid leave per year.\n\n"
        "Keywords: leave, days, approval"
    )
    assert detect.raw_chunk_text(stored) == "Employees get 21 days of paid leave per year."
    assert detect.raw_chunk_text("Plain chunk with no additions.") == "Plain chunk with no additions."


def test_exact_copy_is_duplicate():
    a = detect.sentences(POLICY)
    assert detect.verdict(detect.containment(a, a), detect.containment(a, a)) == "duplicate"


def test_one_changed_number_is_shown_not_hidden():
    a = detect.sentences(POLICY)
    b = detect.sentences(POLICY.replace("21 days", "18 days"))
    assert detect.containment(a, b) == 0.75  # the changed sentence is not "the same"
    changed = detect.changed_sentences(a, b)
    assert changed == [("Employees get 21 days of paid leave per year.",
                        "Employees get 18 days of paid leave per year.")]  # as written


def test_policy_inside_handbook_is_contained_not_duplicate():
    policy = detect.sentences(POLICY)
    handbook = detect.sentences(
        POLICY + " The office opens at nine in the morning. Laptops are issued on the first day. "
        "Expenses are reimbursed within thirty days. Travel must be booked through the portal. "
        "Security badges must be worn at all times."
    )
    assert detect.verdict(detect.containment(policy, handbook),
                          detect.containment(handbook, policy)) == "contained"


def test_sharing_and_personal():
    public = Doc("1", "Leave Policy", "google", True, ())
    private = Doc("2", "Copy of Leave Policy", "google", False, ("a@x.com", "b@x.com"))
    only_me = Doc("3", "Leave Policy (mine)", "google", False, ("a@x.com",))
    assert detect.same_sharing(public, Doc("4", "x", "google", True, ("ignored@x.com",)))
    assert not detect.same_sharing(public, private)
    assert only_me.personal and not private.personal and not public.personal


def test_series_titles():
    a = Doc("1", "Status – 12 Nov", "google", True, ())
    b = Doc("2", "Status – 19 Nov", "google", True, ())
    c = Doc("3", "Leave Policy", "google", True, ())
    assert detect.looks_like_series(a, b)
    assert not detect.looks_like_series(a, c)
    assert not detect.looks_like_series(c, c)


def test_candidate_pairs_are_nearest_and_once():
    vectors = np.array([[1.0, 0.0], [0.99, 0.05], [0.0, 1.0]])
    pairs = detect.candidate_pairs(["a", "b", "c"], vectors, neighbours=2, min_cosine=0.9)
    assert [(a, b) for a, b, _ in pairs] == [("a", "b")]
