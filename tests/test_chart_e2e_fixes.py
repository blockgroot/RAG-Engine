"""Four chart faults seen on production (22 Dec 2026)."""
from __future__ import annotations

import pytest

from app.insights.resolve import AskIntent
from app.doctables.store import TableRef
from app.insights import describe, tables
from app.insights.resolve import ChartSpec, _typed_state

_NAMES = {("linear", "issue_state"): {"state": ["Backlog", "In Progress", "Done"],
                                      "subject": ["Engineering", "Syvora"]}}


def _metric_key():
    from app.insights import registry
    m = next(m for m in registry.METRICS.values() if m.provider == "linear" and "state" in m.dims
             and m.kind == "issue_state")
    return m.key


@pytest.fixture
def intent():
    key = _metric_key()
    return lambda **kw: AskIntent("chart", spec=ChartSpec(
        metric=key, group_by=kw.pop("group_by", None), period="month", chart="line", **kw))


def test_typed_state_beats_the_open_group(intent):
    out = _typed_state(intent(filters=(("state", "open"),)),
                       "How many Linear issues are in Backlog?", _NAMES)
    assert out.spec.filters == (("state", "Backlog"),)


def test_typed_state_is_never_a_team(intent):
    out = _typed_state(intent(focus="Backlog"), "How many Linear issues are in Backlog?", _NAMES)
    assert out.spec.focus is None and out.spec.filters == (("state", "Backlog"),)


def test_no_typed_state_leaves_the_pick(intent):
    i = intent(filters=(("state", "open"),))
    assert _typed_state(i, "How many open Linear issues?", _NAMES) is i


def test_state_breakdown_is_not_narrowed(intent):
    i = intent(group_by="state")
    assert _typed_state(i, "Backlog vs Done by state", _NAMES) is i


def test_title_does_not_repeat_the_measure():
    col = {"name": "Average first-response time (minutes)"}
    assert describe.table_title("average", col, "Period", None) == "Average first-response time by Period"
    assert describe.table_title("sum", {"name": "Salary"}, "Team", None) == "Total Salary by Team"


def test_stand_in_table_is_refused():
    table = TableRef(id="t1", name="Q3 2026 Sales Review.docx", row_count=3, truncated=False,
                     notes=(), document_title="Q3 2026 Sales Review.docx", provider="google",
                     source_uri=None, columns=(
        {"key": "c0", "name": "Period", "type": "category", "samples": ["July"]},
        {"key": "c1", "name": "Deals", "type": "number", "samples": ["6"]},
    ))
    with pytest.raises(tables.TableRefusal, match="Deals"):
        tables.parse_pick({"table": "T1", "value": "Deals", "group_by": "Period",
                           "is_the_figure_asked": False}, {"T1": table})


def test_counted_answer_states_total_for_activity_counts():
    from types import SimpleNamespace

    from app.api.chat_stream import _counted_answer
    chart = {"measure": "count", "unit": "issues", "points": [
        {"bucket": "2026-10-01", "value": 15}, {"bucket": "2026-11-01", "value": 4}]}
    text = _counted_answer(SimpleNamespace(chart=chart, chart_period="month", answer="Issues"))
    assert "Total: 19" in text
    chart["measure"] = "median"
    assert "Total" not in _counted_answer(SimpleNamespace(chart=chart, chart_period="month",
                                                          answer="Issues"))


def test_count_reads_at_least_the_default_window(intent):
    from app.agent.routing import _count_window
    assert _count_window(intent(filters=(("state", "Backlog"),)).spec).period == "month"
    day = intent(filters=(("state", "Backlog"),)).spec
    from dataclasses import replace
    assert _count_window(replace(day, period="day")).period == "month"
    assert _count_window(replace(day, period="day", days=7)).period == "day"
    assert _count_window(replace(day, period="quarter")).period == "quarter"


def test_stand_in_is_not_rescued_by_the_named_page(monkeypatch):
    from app.insights import resolve
    table = TableRef(id="t1", name="Q3 2026 Sales Review.docx", row_count=3, truncated=False,
                     notes=(), document_title="Q3 2026 Sales Review", provider="google",
                     source_uri=None, columns=(
        {"key": "c0", "name": "Period", "type": "category", "samples": ["July"]},
        {"key": "c1", "name": "Deals", "type": "number", "samples": ["6"]},
    ))
    reply = ('{"intent": "chart", "metric": null, "table": "T1", "value": "Deals", '
             '"group_by": "Period", "is_the_figure_asked": false, "period": "month"}')
    monkeypatch.setattr("app.llm.structured.generate_json", lambda *a, **k: reply)
    out = resolve.classify_question(
        "Chart the revenue by region from the Q3 2026 Sales Review",
        providers=["google"], llm=object(), fail_open=False, tables=[table])
    assert out.kind == "refuse" and out.stand_in and "Deals" in out.message
