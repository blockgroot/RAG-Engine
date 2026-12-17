"""A figure no passage holds sends the answer to the audit, even with the audit off."""

from __future__ import annotations

from app.config.settings import AuditSettings, RagSettings, RecoverySettings, ReuseSettings
from app.rag.pipeline import RagPipeline
from app.security.numbers import unbacked_figures

from .fakes import KeywordEmbedder, RecordingLLM, RecordingVectorStore

ORG = "org-figures"
FALLBACK = "I don't have information on that in the available policy documents."


def _answer(reply: str, verdict: str = "VERDICT: UNGROUNDED\nREASON: invented", *,
            check_figures: bool = True):
    llm = RecordingLLM(answer=reply, audit_verdict=verdict)
    pipe = RagPipeline(
        llm=llm,
        embedder=KeywordEmbedder(),
        store=RecordingVectorStore(ORG, content="leave: 25 days"),
        settings=RagSettings(top_k=3, similarity_threshold=0.1, fallback_response=FALLBACK),
        memory=None,
        web_search=None,
        retriever=None,
        reuse_settings=ReuseSettings(enabled=False),
        recovery_settings=RecoverySettings(enabled=False),
        audit_settings=AuditSettings(enabled=False, check_figures=check_figures),
    )
    return llm, pipe.answer("How many leave days do I get?", org_id=ORG)


def test_backed_figure_costs_no_audit_call():
    llm, result = _answer("MODE: A\n\nEmployees get 25 days of paid annual leave.")
    assert result.answered is True
    assert llm.audit_calls == 0


def test_invented_figure_is_audited_and_refused():
    llm, result = _answer("MODE: A\n\nEmployees get 30 days of paid annual leave.")
    assert llm.audit_calls == 1
    assert result.answered is False
    assert result.audit_downgraded is True


def test_a_worked_sum_the_audit_accepts_stays():
    llm, result = _answer(
        "MODE: A\n\nWith 25 days and 5 carried over you have 30 days.",
        verdict="VERDICT: GROUNDED\nREASON: (none)",
    )
    assert llm.audit_calls == 1
    assert result.answered is True


def test_figures_compare_by_digits_and_skip_list_numbering():
    assert unbacked_figures("Bonus is ₹1,20,000.", ["bonus 120000"]) == []
    assert unbacked_figures("Rate 25.0%", ["rate 25%"]) == []
    assert unbacked_figures("1. Fill the form\n2. Wait", ["none"]) == []
    assert unbacked_figures("Due on 2026-03-15", ["due 15 March 2026"]) == ["3"]


def test_switched_off_no_figure_check():
    llm, result = _answer("MODE: A\n\nEmployees get 30 days.", check_figures=False)
    assert llm.audit_calls == 0
    assert result.answered is True
