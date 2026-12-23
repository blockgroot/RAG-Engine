"""A chart's "Which one?" refusal offers its real values as one-click re-asks.

The refusal text is unchanged; the choices ride beside it. A word the question
does not hold as typed offers nothing (no guessed rewrite).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agent import insights_agent
from app.agent.base import AgentResponse
from app.api.chat_stream import _choices
from app.insights.resolve import CannotChart


def _table():
    return SimpleNamespace(name="Leads", column=lambda key: {"name": "Owner"})


def test_ambiguous_value_raises_with_choices(monkeypatch):
    monkeypatch.setattr("app.doctables.store.list_values",
                        lambda table, key: ["Rahul Sharma", "Rahul Verma", "Priya"])
    with pytest.raises(CannotChart) as err:
        insights_agent._match_table_value(_table(), "c0", "rahul")
    assert str(err.value) == '"rahul" matches more than one: Rahul Sharma, Rahul Verma. Which one?'
    assert err.value.choices == ("Rahul Sharma", "Rahul Verma")
    assert err.value.typed == "rahul"


def test_missing_value_offers_no_choices(monkeypatch):
    monkeypatch.setattr("app.doctables.store.list_values", lambda table, key: ["Priya"])
    with pytest.raises(CannotChart) as err:
        insights_agent._match_table_value(_table(), "c0", "zed")
    assert err.value.choices == ()


def test_choices_are_the_question_reasked():
    result = AgentResponse(answer="x", grounded=False,
                           choices=("Rahul Sharma", "Rahul Verma"), choice_typed="rahul")
    assert _choices("Deals closed by Rahul last month", result) == [
        {"label": "Rahul Sharma", "ask": "Deals closed by Rahul Sharma last month"},
        {"label": "Rahul Verma", "ask": "Deals closed by Rahul Verma last month"},
    ]


def test_word_not_in_question_offers_nothing():
    result = AgentResponse(answer="x", grounded=False, choices=("A", "B"), choice_typed="rahul")
    assert _choices("Deals closed by R. last month", result) == []
    assert _choices("anything", AgentResponse(answer="x", grounded=False)) == []
