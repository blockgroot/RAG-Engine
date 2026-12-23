"""A company with its own key (Admin > Model) has its background work done on
its admin's model and key; a company without one uses ours. Nobody is
charged either way, and the company is named where the work is done."""

from __future__ import annotations

import pytest

from app.askfriend import reply_pick
from app.ingestion import contextualize
from app.llm import org_model, routed
from app.llm.background import for_company
from app.llm.base import LLMProvider
from app.llm.openai_provider import OpenAICompatProvider
from app.llm.routed import PayerKeyProvider

_REAL_PAYER_CHOICE = routed.payer_choice


@pytest.fixture(autouse=True)
def _no_key_reads(monkeypatch):
    monkeypatch.setattr(routed, "payer_choice", lambda org_id, user_id=None: None)


class _Ours(LLMProvider):
    model = "claude-haiku-5-5"
    billing = "background"
    last_truncated = False

    def __init__(self):
        self.calls = 0

    def generate(self, prompt, *, max_tokens=None):
        self.calls += 1
        return "ours"


def _org(version="1", model="gpt-5-mini"):
    return org_model.OrgModel(model=model, api_key="sk-company", base_url="https://api.example.com/v1",
                              preset="openai", label="Company", version=version)


@pytest.fixture
def company(monkeypatch):
    saved = {"o1": _org()}
    monkeypatch.setattr(org_model, "get_org_model", lambda org_id: saved.get(org_id))
    monkeypatch.setattr(
        routed, "payer_choice",
        lambda org_id, user_id=None: routed.COMPANY_PREFIX + saved[org_id].model if org_id in saved else None)
    return saved


def test_no_company_named_uses_ours(company):
    ours = _Ours()
    assert PayerKeyProvider(ours).active() is ours


def test_a_company_without_a_key_uses_ours(company):
    ours = _Ours()
    with for_company("o2"):
        assert PayerKeyProvider(ours).active() is ours


def test_a_company_with_a_key_uses_its_model_and_key(company):
    llm = PayerKeyProvider(_Ours())
    with for_company("o1"):
        client = llm.active()
        assert isinstance(client, OpenAICompatProvider)
        assert client.model == "gpt-5-mini"
        assert client.billing == "background"  # their key, nobody charged
        assert llm.active() is client  # built once
    company["o1"] = _org(version="2")  # the admin rotated the key
    with for_company("o1"):
        assert llm.active() is not client


def test_an_unreadable_company_model_still_does_the_work_on_ours(monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr("app.llm.org_model.get_org_model_summary", broken)
    monkeypatch.setattr("app.llm.own_model.own_in_use", lambda *a, **k: None)
    monkeypatch.setattr(routed, "payer_choice", _REAL_PAYER_CHOICE)
    ours = _Ours()
    with for_company("o1"):
        assert PayerKeyProvider(ours).active() is ours


def test_the_cut_flag_comes_from_the_client_that_answered(monkeypatch):
    class _Cut(_Ours):
        def generate(self, prompt, *, max_tokens=None):
            self.last_truncated = True
            return "cut"

    llm = PayerKeyProvider(_Ours())
    monkeypatch.setattr(llm, "active", lambda: _Cut())
    llm.generate("p")
    assert llm.last_truncated is True


# -- call sites name the company ----------------------------------------------


class _Seen(LLMProvider):
    model = "seen"

    def __init__(self, reply="ok"):
        self.companies, self.reply = [], reply

    def generate(self, prompt, *, max_tokens=None):
        self.companies.append(routed.selected_org())
        return self.reply


def test_contextualizing_is_the_companys_work(monkeypatch):
    monkeypatch.setattr(contextualize, "wait_for_background_slot", lambda *a, **k: True)
    monkeypatch.setattr("app.llm.aux_budget.take", lambda *a, **k: True)
    llm = _Seen()
    contextualize._call(llm, "p", max_tokens=10, org_id="o1")
    assert llm.companies == ["o1"]


def test_reply_pick_is_the_companys_work():
    llm = _Seen('{"answering": [1]}')
    reply_pick.answering("q?", [{"text": "yes"}], llm=llm, org_id="o1")
    assert llm.companies == ["o1"]


def test_pipeline_background_stages_are_the_companys_work():
    from app.config.settings import MemorySettings, RagSettings, RecoverySettings, ReuseSettings
    from app.llm.stages import STAGE_REWRITE
    from app.rag.pipeline import RagPipeline

    from .fakes import InMemoryConversationStore, KeywordEmbedder, RecordingVectorStore

    aux = _Seen("Who approves it?")
    pipe = RagPipeline(
        llm=_Seen(), llm_aux=aux, embedder=KeywordEmbedder(), store=RecordingVectorStore("o1"),
        settings=RagSettings(top_k=5, similarity_threshold=0.35, fallback_response="idk"),
        memory=InMemoryConversationStore(), web_search=None,
        memory_settings=MemorySettings(recent_turns=3), retriever=None,
        reuse_settings=ReuseSettings(enabled=False), recovery_settings=RecoverySettings(enabled=False),
    )
    pipe._generate_text(STAGE_REWRITE, "p", org_id="o1")
    assert aux.companies == ["o1"]


# -- on its own key, Handbook restricts nothing --------------------------------


@pytest.fixture
def own_key(monkeypatch):
    monkeypatch.setattr(org_model, "has_own_model", lambda org_id: org_id == "o1")


def test_no_daily_cap_on_a_companys_own_key(own_key, monkeypatch):
    from app.llm import aux_budget

    class _Empty:
        def take(self, *a, **k):
            return type("D", (), {"allowed": False})()

        def levels(self, *a, **k):
            return [0]

    monkeypatch.setattr(aux_budget, "build_rate_limiter", lambda: _Empty())
    assert aux_budget.take("o1") is True and aux_budget.spent("o1") is False
    assert aux_budget.take("o2") is False and aux_budget.spent("o2") is True  # ours: capped


def test_no_wait_for_our_window_on_a_companys_own_key(own_key):
    from app.config.settings import LLMPacingSettings
    from app.llm import pacing

    pacing.reset_for_tests()
    try:
        settings = LLMPacingSettings(max_rpm=2, reserve_rpm=1, max_wait_seconds=0.0)
        pacing.record()
        assert pacing.wait_for_background_slot(settings, org_id="o1") is True
        assert pacing.wait_for_background_slot(settings, org_id="o2") is False  # ours: waits
    finally:
        pacing.reset_for_tests()


def test_company_key_calls_are_not_counted_in_our_window(company):
    llm = PayerKeyProvider(_Ours())
    with for_company("o1"):
        assert llm.active()._paced is False
