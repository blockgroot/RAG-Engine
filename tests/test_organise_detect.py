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


def test_conflicting_figures_across_different_documents():
    handbook = detect.sentences(
        "Welcome to the company. Employees get 18 days of paid leave per year. "
        "The office opens at nine in the morning."
    )
    policy = detect.sentences(POLICY)
    assert detect.number_conflicts(policy, handbook) == [
        ("Employees get 21 days of paid leave per year.", "Employees get 18 days of paid leave per year.")]
    # Same figures, or different wording with no number, is no conflict.
    assert detect.number_conflicts(policy, policy) == []
    assert detect.number_conflicts(detect.sentences("Leave must be approved by the manager."),
                                   detect.sentences("Leave must be approved by the director.")) == []


def _pair(a_title, b_title, a_text, b_text, *, a_provider="google", b_provider="google", b_public=True,
          a_edited=None, b_edited=None):
    a = Doc("1", a_title, a_provider, True, (), a_edited)
    b = Doc("2", b_title, b_provider, b_public, () if b_public else ("x@a.com", "y@a.com"), b_edited)
    sa, sb = detect.sentences(a_text), detect.sentences(b_text)
    return detect.Pair(a, b, 0.9, detect.containment(sa, sb), detect.containment(sb, sa),
                       detect.changed_sentences(sa, sb), detect.number_conflicts(sa, sb))


def test_pair_verdicts():
    handbook = POLICY + " The office opens at nine. Laptops are issued on day one. Badges are worn at all times."
    changed = handbook.replace("21 days", "18 days").replace(POLICY.split(". ")[1], "Managers approve leave in Keka")
    # A copy across tools or sharing is not a copy; a differing figure is still a conflict.
    assert _pair("Leave", "Leave", POLICY, POLICY).verdict == "duplicate"
    assert _pair("Leave", "Leave", POLICY, POLICY, b_provider="notion").verdict == "related"
    assert _pair("Leave", "Handbook", "Employees get 21 days of paid leave per year. Other text here entirely.",
                 changed, b_provider="notion").verdict == "conflict"
    # A series of records ("Status 12 Nov") differs in numbers by nature.
    assert _pair("Status 12 Nov", "Status 19 Nov", "We shipped 4 features this week.",
                 "We shipped 6 features this week.").verdict == "related"


def test_outdated_versions_by_title():
    docs = [Doc("1", "Holiday List 2024", "google", True, ()),
            Doc("2", "Holiday List 2026", "notion", True, ()),
            Doc("3", "Holiday List 2025", "google", True, ()),
            Doc("4", "Onboarding v2", "notion", True, ()),
            Doc("5", "Onboarding v3", "notion", True, ()),
            Doc("6", "Status 12 Nov", "google", True, ()),
            Doc("7", "Status 19 Nov", "google", True, ())]
    found = {(o.id, n.id) for o, n in detect.outdated_pairs(docs)}
    # Within one tool: the Notion 2026 list does not replace Drive's; Drive's 2025 does.
    assert found == {("1", "3"), ("4", "5")}


def test_summary_with_a_wrong_figure_is_a_conflict_not_a_copy():
    """Keeping the policy never replaces a summary inside it, so a wrong figure
    there must reach Conflicts, where the admin fixes it in the tool."""
    lines = [f"Rule number {w} applies to every team in the company." for w in
             ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")]
    policy = " ".join(lines + ["Employees get 21 days of paid leave per year.", "Badges are worn at all times.",
                               "Laptops are issued on day one.", "The office opens at nine each day."])
    summary = " ".join(lines + ["Employees get 18 days of paid leave per year."])
    assert _pair("Leave Policy", "Leave summary", summary, policy).verdict == "conflict"
    fixed = summary.replace("18 days", "21 days")
    assert _pair("Leave Policy", "Leave summary", fixed, policy).verdict == "contained"


def test_old_version_without_a_year_in_the_title():
    """Similar titles, most of the text shared BOTH ways, edited on different days."""
    lines = [f"Rule number {w} applies to every team in the company." for w in
             ("one", "two", "three", "four", "five", "six", "seven", "eight")]
    old = " ".join(lines + ["Employees get 18 days of paid leave per year.", "Leave is approved by HR."])
    new = " ".join(lines + ["Employees get 21 days of paid leave per year.", "Leave is approved by the manager."])
    dated = dict(a_edited="2026-01-10T09:00:00+00:00", b_edited="2026-11-02T09:00:00+00:00")
    for title in ("Leave Policy (new)", "Copy of Leave Policy", "Leave Polcy", "Leave Policy"):
        assert _pair("Leave Policy", title, old, new, **dated).verdict == "outdated", title
    # Same text both ways is still a copy; a different tool or audience is never one.
    assert _pair("Leave Policy", "Leave Policy (new)", new, new, **dated).verdict == "duplicate"
    assert _pair("Leave Policy", "Leave Policy (new)", old, new, b_provider="notion", **dated).verdict == "conflict"
    assert _pair("Leave Policy", "Leave Policy (new)", old, new, b_public=False, **dated).verdict == "conflict"
    # Unrelated titles, the same day, or an unknown date: not an old version.
    assert _pair("Leave Policy", "Time-off rules", old, new, **dated).verdict == "conflict"
    assert _pair("Leave Policy", "Leave Policy (new)", old, new, a_edited="2026-11-02T08:00:00+00:00",
                 b_edited="2026-11-02T17:00:00+00:00").verdict == "conflict"
    assert _pair("Leave Policy", "Leave Policy (new)", old, new).verdict == "conflict"
    # A summary (all of it in the policy, little of the policy in it) stays a conflict.
    summary = " ".join(lines[:4] + ["Employees get 18 days of paid leave per year."])
    assert _pair("Leave Policy summary", "Leave Policy", summary, new, **dated).verdict == "conflict"
    # A series of records is never versions.
    assert _pair("Status 12 Nov", "Status 19 Nov", old, new, **dated).verdict == "related"


class _Embed:
    """A fake embedder: each text's vector is set by the test; counts calls."""

    def __init__(self, vectors=None, fail=False):
        self.vectors, self.fail, self.calls = vectors or {}, fail, []

    def __call__(self, texts):
        self.calls.append(texts)
        if self.fail:
            raise RuntimeError("embedding service down")
        return [self.vectors[t] for t in texts]


def _unit(cos):
    """Two unit vectors with this cosine."""
    return [1.0, 0.0], [cos, (1 - cos * cos) ** 0.5]


def test_template_line_on_different_subjects_is_dropped_free():
    embed = _Embed()
    assert detect.same_subject([(0.54, "Referral: effective 21 Jan", "Bonus: effective 5 Aug")], embed) == [False]
    assert embed.calls == []


def test_same_subject_chunk_is_kept_free():
    embed = _Embed()
    assert detect.same_subject([(0.999, "Leave: 21 days", "Leave copy: 18 days")], embed) == [True]
    assert embed.calls == []


def test_unclear_line_is_embedded_once():
    near, far = _unit(0.92), _unit(0.83)
    embed = _Embed({"WFH: 2 days": near[0], "Handbook: 3 days": near[1],
                    "A: questions to hr": far[0], "B: questions to hr": far[1]})
    checks = [(0.65, "WFH: 2 days", "Handbook: 3 days"), (0.7, "A: questions to hr", "B: questions to hr"),
              (0.95, "x", "y")]
    assert detect.same_subject(checks, embed) == [True, False, True]
    assert len(embed.calls) == 1 and "x" not in embed.calls[0]


def test_missing_chunk_is_unclear():
    v = _unit(0.9)
    embed = _Embed({"a": v[0], "b": v[1]})
    assert detect.same_subject([(None, "a", "b")], embed) == [True]
    assert len(embed.calls) == 1


def test_embedding_failure_drops_only_the_unclear_lines():
    embed = _Embed(fail=True)
    assert detect.same_subject([(0.7, "a", "b"), (0.95, "c", "d")], embed) == [False, True]
