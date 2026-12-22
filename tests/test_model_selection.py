"""Multi-Model Selection: routing, isolation, and the cache key.

These assert the properties that are *silently* wrong when broken — a model
that never actually changes, a cached answer served across models, a leaked
selection between requests — rather than that the wiring exists.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.config.settings import ClaudeSettings, OllamaSettings, OpenRouterSettings
from app.llm import catalog
from app.llm.base import ChatResult, LLMProvider
from app.llm.routed import (
    RoutedLLMProvider,
    answering_model,
    selected_model,
    use_model,
)


class _Recording(LLMProvider):
    """Stands in for a real endpoint; records the model it was asked for."""

    def __init__(self, model: str) -> None:
        self.model = model
        self.calls: list[str] = []
        self.last_resolved_model: str | None = None

    def generate(self, prompt: str, *, max_tokens: int | None = None) -> str:
        self.calls.append(prompt)
        self.last_resolved_model = self.model
        return f"answered by {self.model}"

    def generate_with_tools(self, messages, tools=None, tool_choice=None, timeout=None):
        self.last_resolved_model = self.model
        return ChatResult(text="ok", tool_calls=[])


@pytest.fixture(autouse=True)
def _reset_selection():
    """Every test starts on the default path and leaves it that way."""
    use_model(None)
    yield
    use_model(None)


@pytest.fixture
def routed():
    default = _Recording("default-model")
    provider = RoutedLLMProvider(
        default,
        settings=OpenRouterSettings(api_key="test-key", base_url="http://openrouter.test"),
        ollama=OllamaSettings(api_key="test-key", base_url="http://ollama.test"),
        claude=ClaudeSettings(api_key="test-key", base_url="http://claude.test"),
    )
    return provider, default


# --------------------------------------------------------------------------
# Dispatch
# --------------------------------------------------------------------------
def test_no_selection_uses_the_default_provider(routed):
    """The whole safety story: untouched dropdown == today's behaviour."""
    provider, default = routed
    assert provider.generate("hi") == "answered by default-model"
    assert default.calls == ["hi"]


def test_auto_is_identical_to_no_selection(routed):
    provider, default = routed
    use_model(catalog.AUTO)
    assert selected_model() is None
    assert provider.generate("hi") == "answered by default-model"


def test_selection_routes_away_from_the_default(routed):
    """A picked model must not quietly answer from the default anyway."""
    provider, default = routed
    picked = catalog.CLAUDE_MODELS[0].id
    use_model(picked)
    assert provider.active().model == picked
    assert default.calls == []


def test_client_is_built_once_per_model(routed):
    """Cached per model — a new client per request would leak connections."""
    provider, _ = routed
    use_model(catalog.CLAUDE_MODELS[0].id)
    first = provider.active()
    second = provider.active()
    assert first is second


def test_falls_back_to_default_when_its_backend_is_unconfigured():
    """A stray model on a deployment without a key must not break chat."""
    default = _Recording("default-model")
    provider = RoutedLLMProvider(default, claude=ClaudeSettings(api_key=None))
    use_model(catalog.CLAUDE_MODELS[0].id)
    assert provider.generate("hi") == "answered by default-model"


# --------------------------------------------------------------------------
# Reporting which model answered
# --------------------------------------------------------------------------
def test_answering_model_is_recorded_on_generate(routed):
    provider, _ = routed
    provider.generate("hi")
    assert answering_model() == "default-model"


def test_answering_model_resets_between_requests(routed):
    """A pooled thread must not report the previous request's model."""
    provider, _ = routed
    provider.generate("hi")
    assert answering_model() is not None
    use_model(None)  # next request begins
    assert answering_model() is None


# --------------------------------------------------------------------------
# Cache isolation — a wrong key here is a WRONG ANSWER, not a slow one
# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
# Validation at the trust boundary
# --------------------------------------------------------------------------
@pytest.mark.parametrize("value", [None, "", "auto", catalog.CLAUDE_MODELS[0].id])
def test_selectable_accepts_auto_blank_and_catalogued_ids(value):
    assert catalog.is_selectable(value)


@pytest.mark.parametrize(
    "value",
    ["openai/gpt-4o", "../../etc/passwd", "deepseek/deepseek-chat-v3.1"],
)
def test_selectable_rejects_anything_uncatalogued(value):
    """An uncatalogued id must never reach an outbound call or a cache key."""
    assert not catalog.is_selectable(value)


def test_aux_provider_is_not_routable():
    """Ingest contextualization must never follow a member's model choice.

    Chunks authored by different models would be ranked against each other in
    one index. The aux provider follows only whose KEY pays (the company's own
    model, else ours): one model per company corpus, never the picker.
    """

    import app.llm.factory as factory_module
    from app.llm.routed import PayerKeyProvider

    source = __import__("inspect").getsource(factory_module.build_background_llm_provider)
    assert "RoutedLLMProvider" not in source and "PayerKeyProvider" in source
    use_model(catalog.CLAUDE_MODELS[0].id, org_id="o")                 # a pick
    aux = PayerKeyProvider(default=_Recording("aux"))
    assert aux.active() is aux._default


# --------------------------------------------------------------------------
# Schedulers — the report surface
# --------------------------------------------------------------------------
def test_scheduler_reports_always_use_the_configured_model(monkeypatch):
    """A scheduled run is UNATTENDED, so it never follows a model choice.

    A chat answer from a flaky free model costs one retry the person can see.
    A failed report burns retry attempts and is noticed only when the mail
    never arrives — so reports are pinned even if something upstream left a
    selection set in this context.
    """
    from datetime import datetime, timezone

    from app.schedulers import runner
    from app.schedulers.activity import ActivityDigest, ActivityItem
    from app.schedulers.store import Scheduler

    seen: list[str | None] = []

    class _Probe:
        def generate(self, prompt, **kwargs):
            seen.append(selected_model())
            return "report"

    now = datetime.now(timezone.utc)
    scheduler = Scheduler(
        id="s", org_id="o", user_id="u", connection_id="c", provider="slack",
        frequency="weekly", prompt="p", status="active", last_run_at=now,
        next_run_at=now, attempts=0, last_error=None, created_at=now,
    )
    monkeypatch.setattr(
        runner, "get_user", lambda _: type("U", (), {"email": "a@b.c"})()
    )
    monkeypatch.setattr(
        runner, "fetch_activity",
        lambda *a, **k: ActivityDigest(items=(ActivityItem(summary="x"),), text="x"),
    )
    monkeypatch.setattr(
        runner.reports, "save_report", lambda **kw: type("R", (), {"id": "r"})()
    )
    # No report delivered yet (the runner asks before writing; the ids here are fakes).
    monkeypatch.setattr(runner.reports, "delivered_window_end", lambda *a, **k: None)
    monkeypatch.setattr(
        runner, "send_scheduler_report_email_safe", lambda *a, **k: False
    )

    # Deliberately hostile: a selection is live when the run starts.
    use_model(catalog.CLAUDE_MODELS[0].id)
    runner.run_scheduler_once(scheduler, llm=_Probe())

    assert seen == [None], "a report must generate on the configured model"


# --------------------------------------------------------------------------
# Reasoning-token starvation (production incident)
# --------------------------------------------------------------------------
class _EmptyContentClient:
    """An endpoint that spends the whole token cap on internal reasoning.

    This is what a reasoning model actually returns: content is None,
    finish_reason is "length", and completion_tokens equals the cap. Note
    ``reasoning: {"exclude": True}`` does NOT prevent it — that strips
    reasoning from the RESPONSE while the tokens are still generated and still
    counted against max_tokens.
    """

    def __init__(self) -> None:
        self.chat = self

    @property
    def completions(self):
        return self

    def create(self, **kwargs):
        cap = kwargs.get("max_tokens") or 0

        class _Msg:
            content = None
            tool_calls = None

        class _Choice:
            message = _Msg()
            finish_reason = "length"

        class _Usage:
            prompt_tokens = 2300
            completion_tokens = cap

        class _Resp:
            choices = [_Choice()]
            usage = _Usage()
            model = "some/reasoning-model:free"

        return _Resp()


def test_empty_content_error_names_the_model_and_the_cause():
    """The bare message "empty message content" cost a debugging session.

    It said nothing about WHICH of the selectable models failed or WHY, so the
    log was indistinguishable from a dead endpoint. The message must carry
    enough to diagnose it from the log alone.
    """
    from app.core.exceptions import LLMProviderError
    from app.llm.openai_provider import OpenAICompatProvider

    provider = OpenAICompatProvider(model="some/reasoning-model:free", api_key="k")
    provider._client = _EmptyContentClient()

    with pytest.raises(LLMProviderError) as exc:
        provider.generate("a grounded prompt", max_tokens=700)

    message = str(exc.value)
    assert "some/reasoning-model:free" in message, "must name the model"
    assert "finish_reason=length" in message, "must say why it was empty"
    assert "completion_tokens=700" in message, "must show the cap was consumed"
    assert "reasoning" in message.lower(), "must point at the actual cause"


def test_no_catalogued_model_is_a_known_reasoning_model():
    """Reasoning models cannot work under RAG_MAX_ANSWER_TOKENS=700.

    They return empty content, which is a hard LLMProviderError — chat shows an
    error instead of an answer. Verified in production, so these ids stay out
    until the admission test proves otherwise.
    """
    starved = {
        "dots-studio/dots-3-note-preview:free",
        "openrouter/free",  # routes to reasoning models at random
    }
    offered = {m.id for m in catalog.ALL_MODELS}
    assert not (offered & starved), (
        f"catalogued model(s) known to starve on the answer cap: {offered & starved}"
    )


# --------------------------------------------------------------------------
# Gemini for machinery, the member's pick for the answer
# --------------------------------------------------------------------------
def test_only_user_facing_stages_follow_the_selected_model():
    """A member's dropdown choice must not reach the grounding machinery.

    Query rewriting, the web-search decision and above all the groundedness
    AUDIT are what the product's guarantees rest on. An auditor running on
    whichever free model someone picked is worse than no auditor, because it
    still returns a verdict. Also keeps it to one OpenRouter call per question,
    which matters on a 50-request/day tier.
    """
    from app.llm.stages import AUX_LLM_STAGES, USER_FACING_LLM_STAGES
    from app.rag.pipeline import RagPipeline

    seen: dict[str, str | None] = {}

    class _Probe:
        model = "probe"
        last_usage = None

        def generate(self, prompt, **kwargs):
            seen[prompt] = selected_model()
            return "MODE: A\n\nok"

    pipeline = RagPipeline.__new__(RagPipeline)
    probe = _Probe()
    pipeline._llm = probe
    pipeline._llm_aux = probe

    picked = catalog.CLAUDE_MODELS[0].id
    use_model(picked)

    every_stage = sorted(AUX_LLM_STAGES | USER_FACING_LLM_STAGES | {"web-decision"})
    for stage in every_stage:
        pipeline._generate_text(stage, prompt=stage)

    for stage in every_stage:
        expected = picked if stage in USER_FACING_LLM_STAGES else None
        assert seen[stage] == expected, (
            f"stage {stage!r} saw model {seen[stage]!r}, expected {expected!r}"
        )

    # The selection survives the internal stages — one must not strand the rest
    # of the request on the default.
    assert selected_model() == picked


def test_audit_never_runs_on_a_members_chosen_model():
    """Called out separately because it is the most expensive one to get wrong."""
    from app.llm.stages import STAGE_AUDIT, USER_FACING_LLM_STAGES

    assert STAGE_AUDIT not in USER_FACING_LLM_STAGES


# --------------------------------------------------------------------------
# Structural audit: no LLM call may bypass the split unnoticed
# --------------------------------------------------------------------------
def test_machinery_call_sites_pin_the_default_model():
    """These call the LLM directly, NOT through RagPipeline._generate_text.

    The stage split cannot reach them, so each has to pin the model itself.
    They are listed by name because the failure is silent: a member's pick
    would quietly start steering a decision rather than an answer, and nothing
    in the response would look wrong.
    """
    import inspect

    from app.agent.github_agent import GitHubAgent
    from app.rag.pipeline import RagPipeline

    machinery = [
        (RagPipeline, "_try_web_search"),
        (GitHubAgent, "_decide_tool"),
    ]
    for cls, name in machinery:
        dotted = f"{cls.__name__}.{name}"
        source = inspect.getsource(getattr(cls, name))
        assert "default_model_only" in source, (
            f"{dotted} calls the LLM outside _generate_text and does not pin "
            "the model — a member's choice would steer machinery"
        )


def test_ingestion_uses_the_unrouted_aux_provider():
    """Ingest contextualization must write one corpus with one model, so it
    never follows a member's pick, guaranteed structurally."""
    import inspect

    import app.ingestion.pipeline as ingest
    import app.llm.factory as factory

    assert "RoutedLLMProvider" not in inspect.getsource(
        factory.build_background_llm_provider
    ), "the background provider must never be wrapped"
    assert "build_llm_provider" not in inspect.getsource(ingest), (
        "ingestion must use the background (unrouted) provider only"
    )


# --------------------------------------------------------------------------
# Multiple backends (Ollama, Gemini, Groq, OpenRouter)
# --------------------------------------------------------------------------
def _routed(openrouter_key=None, groq_key=None, ollama_key=None, gemini_key=None, claude_key=None):
    from app.config.settings import GeminiSettings, GroqSettings, OpenRouterSettings

    return RoutedLLMProvider(
        _Recording("default-model"),
        settings=OpenRouterSettings(api_key=openrouter_key),
        groq=GroqSettings(api_key=groq_key),
        ollama=OllamaSettings(api_key=ollama_key),
        gemini=GeminiSettings(api_key=gemini_key),
        claude=ClaudeSettings(api_key=claude_key),
    )


def test_production_offers_claude_haiku_only():
    """19 Nov 2026: one answering model, paid from the Claude credit and priced
    for the AI spend limits. Gemini runs background work only."""
    from app.config.settings import RateLimitSettings
    from app.security.ai_spend import price_of

    assert [m.id for m in catalog.ALL_MODELS] == ["claude-haiku-5-5"]
    assert all(m.charts for m in catalog.ALL_MODELS)
    settings = RateLimitSettings.from_env()
    assert all(price_of(m.id, settings) for m in catalog.ALL_MODELS)


def test_a_claude_pick_goes_to_claude_with_thinking_off():
    """Built as a Claude default model is: no OpenRouter routing prefs, and
    thinking off so the answer cap is not spent on hidden reasoning."""
    provider = _routed(claude_key="c")
    for model in catalog.CLAUDE_MODELS:
        use_model(model.id)
        client = provider.active()
        assert client.model == model.id
        assert "api.anthropic.com" in str(client.base_url)
        # Each in the form it accepts (Sonnet 5.5 refuses "disabled").
        off = "between_tools" if "sonnet" in model.id else "disabled"
        assert client._extra_body == {"thinking": {"type": off}}


def test_a_backend_without_a_key_falls_back_rather_than_erroring():
    """Offering a model whose backend is unconfigured must not break chat."""
    provider = _routed(groq_key="g", claude_key=None)
    use_model(catalog.CLAUDE_MODELS[0].id)
    assert provider.generate("hi") == "answered by default-model"


def test_picker_only_offers_models_whose_backend_is_configured():
    """A model that would silently answer on the default must not be listed.

    It would come back labelled with a model that never ran, which is worse
    than not offering it.
    """
    from app.llm import catalog as cat

    every = _routed("r", "g", "o", "m", "c").configured_backends()
    assert len(cat.as_dicts(every)) == len(cat.ALL_MODELS)

    claude_only = _routed(claude_key="c").configured_backends()
    assert {d["backend"] for d in cat.as_dicts(claude_only)} == {"claude"}

    assert cat.as_dicts(_routed().configured_backends()) == []


def test_picker_has_no_duplicate_labels():
    labels = [m.label for m in catalog.ALL_MODELS]
    assert len(labels) == len(set(labels))


def test_default_option_is_labelled_with_the_configured_model(monkeypatch):
    """The default option shows LLM_MODEL, but its VALUE stays the sentinel.

    "Auto" read as a router that picks a model for you, when it actually means
    one specific model. Only the label moved: if the value ever stops being
    ``catalog.AUTO``, ``normalize`` no longer collapses it and the untouched
    dropdown starts splitting the answer cache and sending a bogus model id.
    """
    from types import SimpleNamespace

    import app.api.chat as chat_module
    from app.api.chat import list_models

    monkeypatch.setenv("LLM_MODEL", "gemini-3.1-flash-lite")
    # Stubbed: the route now also looks up the org's own model, and this test is
    # about the DEFAULT option's label, not about storage.
    monkeypatch.setattr(chat_module.org_model, "get_org_model_summary", lambda _org: None)
    import app.llm.own_model as own_model

    monkeypatch.setattr(own_model, "get_own_model_summary", lambda _org, _user: None)
    payload = list_models(session=SimpleNamespace(org_id="org-1", user_id="user-1"))

    assert payload["default"] == catalog.AUTO == "auto"
    assert payload["default_label"] == "gemini-3.1-flash-lite"

    # A catalogued default shows its label and is not offered a second time:
    # Haiku, the only model, is the default and the list beside it is empty.
    monkeypatch.setenv("LLM_MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("CLAUDE_API_KEY", "c")
    payload = list_models(session=SimpleNamespace(org_id="org-1", user_id="user-1"))
    assert payload["default_label"] == "Claude Haiku 5.5"
    assert payload["models"] == []
    # Not asserted here: the LLM_MODEL-unset case. ``build_llm_provider()``
    # raises ConfigurationError before this route can render a label, so the
    # ``or "Auto"`` fallback is unreachable belt-and-braces, not a branch.


# --- Bring your own model -------------------------------------------------


def _org_model(model, key, preset="openai", version="1"):
    from app.llm.org_model import OrgModel

    return OrgModel(
        model=model,
        api_key=key,
        base_url="https://api.openai.com/v1",
        preset=preset,
        label=model,
        version=version,
    )


def test_two_orgs_naming_the_same_model_do_not_share_a_client(monkeypatch):
    """The leak this feature would otherwise ship.

    ``_clients`` is process-global — one dict per agent singleton, reached by
    every request from every tenant. Keyed by model id alone it was sound only
    while every id was catalogued and credentials came from process env. Two
    orgs both naming a model ``gpt-5`` would then have the second served the
    first's cached client: its retrieved private chunks sent to the first org's
    endpoint on the first org's key, with a perfectly good answer coming back.
    """
    import app.llm.org_model as om
    from app.llm.routed import RoutedLLMProvider, use_model

    keys = {"org-a": "sk-AAAA", "org-b": "sk-BBBB"}
    monkeypatch.setattr(om, "get_org_model", lambda org: _org_model("gpt-5", keys[org]))

    routed = RoutedLLMProvider(default=_Recording("default"))

    use_model("gpt-5", org_id="org-a")
    client_a = routed.active()
    use_model("gpt-5", org_id="org-b")
    client_b = routed.active()

    assert client_a is not client_b
    assert client_a.api_key == "sk-AAAA"
    assert client_b.api_key == "sk-BBBB"


def test_rotating_the_key_is_not_served_from_the_stale_client(monkeypatch):
    """A rotated key must not keep being served by a client built before it."""
    import app.llm.org_model as om
    from app.llm.routed import RoutedLLMProvider, use_model

    current = {"key": "sk-OLD", "version": "1"}
    monkeypatch.setattr(
        om,
        "get_org_model",
        lambda org: _org_model("gpt-5", current["key"], version=current["version"]),
    )
    routed = RoutedLLMProvider(default=_Recording("default"))

    use_model("gpt-5", org_id="org-a")
    assert routed.active().api_key == "sk-OLD"

    current.update(key="sk-NEW", version="2")  # admin saves a new key
    assert routed.active().api_key == "sk-NEW"


def test_an_unknown_model_never_falls_back_to_the_deployment_key(monkeypatch):
    """Fails CLOSED.

    The catalogued path degrades to the default provider when a backend is
    unconfigured, which is right there — the id is one we ship. Here the id
    matched nothing we ship, so degrading would send an arbitrary client-supplied
    model string on OUR OpenRouter key, burning an account-wide 50/day quota
    shared by every tenant.
    """
    import app.llm.org_model as om
    from app.core.exceptions import ConfigurationError
    from app.llm.routed import RoutedLLMProvider, use_model

    monkeypatch.setattr(om, "get_org_model", lambda org: None)
    routed = RoutedLLMProvider(default=_Recording("default"))

    use_model("some-model-nobody-configured", org_id="org-a")
    with pytest.raises(ConfigurationError):
        routed.active()

    # Same for an org whose model exists but is a DIFFERENT id.
    monkeypatch.setattr(om, "get_org_model", lambda org: _org_model("gpt-5", "sk-A"))
    use_model("claude-opus-4", org_id="org-a")
    with pytest.raises(ConfigurationError):
        routed.active()


def test_selected_model_stays_a_string_for_its_two_outside_readers():
    """``org_id`` rides a SEPARATE ContextVar, not a tuple in ``_SELECTED``.

    ``selected_model()`` is read outside routed.py where it must stay a
    plain string: api/chat_stream.py puts it in the ``done`` SSE event (a tuple would
    ship the org_id to the browser).
    """
    from app.llm.routed import selected_model, selected_org, use_model

    use_model("gpt-5", org_id="org-secret-uuid")
    assert selected_model() == "gpt-5"
    assert isinstance(selected_model(), str)
    assert selected_org() == "org-secret-uuid"



def test_org_llm_row_is_not_listed_as_a_data_source():
    """`provider='llm'` shares oauth_connections but is not an ingestable source.

    Every consumer of list_connections assumes "row implies source": the admin
    Sources page calls checkConnectionChanges on each row (which 400s for 'llm'
    and breaks the whole page), and onboarding treats any row as "Connect done".
    """
    import inspect

    from app.auth import credentials

    sql = inspect.getsource(credentials.list_connections)
    assert "provider <> 'llm'" in sql


# --- A provider that rejects our workaround fields ------------------------


class _Rejecting:
    """Fake ``chat.completions`` that 400s while a given field is present.

    Models NVIDIA NIM: one endpoint serving many model families, where
    ``chat_template_kwargs`` is read by exactly one of them and answered with a
    400 by the rest.
    """

    def __init__(self, forbidden: str) -> None:
        self.forbidden = forbidden
        self.calls: list[dict] = []

    def create(self, **kwargs):
        from openai import BadRequestError

        self.calls.append(kwargs)
        if self.forbidden in (kwargs.get("extra_body") or {}):
            raise BadRequestError(
                message="Extra inputs are not permitted",
                response=SimpleNamespace(status_code=400, headers={}, request=None),
                body=None,
            )
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="ready"), finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1),
            model="nvidia/some-model",
        )


def _provider_with(fake, **kwargs):
    from app.llm.openai_provider import OpenAICompatProvider

    provider = OpenAICompatProvider(
        model="nvidia/some-model",
        api_key="nvapi-x",
        base_url="https://integrate.api.nvidia.com/v1",
        **kwargs,
    )
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=fake))
    return provider


def test_an_optional_extra_field_is_dropped_and_the_request_retried():
    """The NVIDIA fix. `chat_template_kwargs` exists for NIM's DeepSeek-v4
    reasoning models, which HANG without it — but NIM answers it with a 400 for
    every family that does not read it, so sending it unconditionally made
    every other NVIDIA model impossible to save. One retry without it turns a
    dead provider into a working one."""
    fake = _Rejecting("chat_template_kwargs")
    provider = _provider_with(
        fake,
        extra_body={"chat_template_kwargs": {"thinking": False}},
        extra_body_optional=True,
    )

    assert provider.generate("hi", max_tokens=700) == "ready"
    assert len(fake.calls) == 2, "expected one rejected call and one retry"
    assert "extra_body" not in fake.calls[1]

    # And the drop is STICKY: the knowledge cost one 400, not one per question.
    assert provider.generate("again", max_tokens=700) == "ready"
    assert len(fake.calls) == 3


def test_openrouters_privacy_extras_are_never_dropped_to_get_an_answer():
    """The one case that must fail instead of retrying.

    OpenRouter's extras carry ``data_collection: "deny"``. A retry without them
    would put the tenant's retrieved private chunks in front of a provider that
    may train on them — so a rejection has to stay a rejection. Asserted on the
    real routing dict, not a copy, so a future edit to it lands here.
    """
    from app.core.exceptions import LLMProviderError
    from app.llm.routed import _ROUTING_PREFS, preset_extra_body

    body, optional = preset_extra_body("openrouter")
    assert body is _ROUTING_PREFS
    assert optional is False, "dropping data_collection=deny is never acceptable"

    fake = _Rejecting("provider")
    provider = _provider_with(fake, extra_body=body, extra_body_optional=optional)

    with pytest.raises(LLMProviderError):
        provider.generate("hi", max_tokens=700)
    assert len(fake.calls) == 1, "must not retry without the privacy preference"


def test_every_preset_base_url_is_one_we_fixed_and_https():
    """A preset's base URL is the whole SSRF mitigation: an admin supplies a
    provider, a model id and a key — never a host. Azure and self-hosted
    endpoints are absent for exactly this reason, so a new preset arriving with
    a templated or plaintext host is the failure to catch here."""
    from app.llm.org_model import PRESETS

    assert len({p.id for p in PRESETS}) == len(PRESETS), "duplicate preset id"
    for preset in PRESETS:
        assert preset.base_url.startswith("https://"), preset.id
        assert "{" not in preset.base_url, f"{preset.id} needs a per-customer host"
        assert preset.label and preset.models_url.startswith("https://"), preset.id


def test_claude_as_the_default_model_is_sent_with_thinking_off():
    """Production, 9 Oct: Haiku spent the chart classifier's 200 tokens thinking
    and returned nothing. The deployment's own model gets its vendor's extras."""
    from app.llm import adapters

    claude = adapters.build_provider(
        adapters.resolve("anthropic", base_url=None, model="claude-haiku-5-5", api_key="k"), timeout=5)
    assert claude._extra_body == {"thinking": {"type": "disabled"}}
    gemini = adapters.build_provider(
        adapters.resolve("google", base_url=None, model="gemini-3.1-flash-lite", api_key="k"), timeout=5)
    assert gemini._extra_body == {"reasoning_effort": "minimal"}  # think minimally, as below


def test_gemini_is_asked_to_think_minimally_and_may_drop_it():
    """Gemini Flash thinks by default and the thinking is billed as output."""
    from app.llm.routed import preset_extra_body

    assert preset_extra_body("google") == ({"reasoning_effort": "minimal"}, True)


def test_each_claude_model_is_sent_the_thinking_off_it_accepts():
    """Verified live: Sonnet 5.5 refuses "disabled", Haiku 5.5 refuses "between_tools"."""
    from app.llm.routed import preset_extra_body

    assert preset_extra_body("anthropic", "claude-sonnet-5-5")[0] == {"thinking": {"type": "between_tools"}}
    assert preset_extra_body("anthropic", "claude-sonnet-5-5-20261001")[0] == {"thinking": {"type": "between_tools"}}
    assert preset_extra_body("anthropic", "claude-haiku-5-5")[0] == {"thinking": {"type": "disabled"}}
    assert preset_extra_body("openrouter", "claude-sonnet-5-5")[0] == preset_extra_body("openrouter")[0]
