"""The company's key offers every chat model on the key's own list.

One request lists the models and proves the key; nothing is test-answered per
model. A model that cannot chart or call tools says so when it is used.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api import llm_model
from app.core.exceptions import ConfigurationError, LLMProviderError
from app.llm import org_model
from app.llm.org_model import OrgModel, get_preset


class _Reply:
    def __init__(self, status: int, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def _serve(monkeypatch, status=200, body=None):
    seen = {}

    def get(url, headers, timeout):
        seen.update(url=url, headers=headers)
        return _Reply(status, body)

    import httpx

    monkeypatch.setattr(httpx, "get", get)
    return seen


def test_a_keys_chat_models_are_listed_without_speech_or_embeddings(monkeypatch):
    seen = _serve(monkeypatch, body={"data": [{"id": "gpt-5"}, {"id": "gpt-5-mini"},
                                               {"id": "text-embedding-3-large"}, {"id": "whisper-1"},
                                               {"id": "gpt-4o-mini-tts"}, {"id": "gpt-image-1"},
                                               {"id": "davinci-002"}, {"id": "gpt-5"}]})
    assert org_model.list_provider_models(get_preset("openai"), "sk-1") == ["gpt-5", "gpt-5-mini"]
    assert seen["url"] == "https://api.openai.com/v1/models"
    assert seen["headers"]["Authorization"] == "Bearer sk-1"


def test_gemini_ids_lose_their_models_prefix(monkeypatch):
    _serve(monkeypatch, body={"data": [{"id": "models/gemini-3.1-pro"}]})
    assert org_model.list_provider_models(get_preset("google"), "k") == ["gemini-3.1-pro"]


def test_anthropic_is_listed_on_its_own_api(monkeypatch):
    seen = _serve(monkeypatch, body={"data": [{"id": "claude-haiku-5-5"}]})
    assert org_model.list_provider_models(get_preset("anthropic"), "sk-ant") == ["claude-haiku-5-5"]
    assert seen["url"].startswith("https://api.anthropic.com/v1/models")
    assert seen["headers"]["x-api-key"] == "sk-ant"


def test_a_refused_key_and_a_missing_list_are_told_apart(monkeypatch):
    _serve(monkeypatch, status=401, body={})
    with pytest.raises(ConfigurationError, match="refused this API key") as refused:
        org_model.list_provider_models(get_preset("openai"), "bad")
    assert not isinstance(refused.value, org_model.ModelListUnavailable)
    _serve(monkeypatch, status=404, body={})
    with pytest.raises(org_model.ModelListUnavailable):
        org_model.list_provider_models(get_preset("cohere"), "k")


def _listed(monkeypatch, models):
    monkeypatch.setattr(org_model, "list_provider_models", lambda preset, key: models)


def test_every_chat_model_the_key_lists_is_saved_without_picking(monkeypatch):
    _listed(monkeypatch, ["gpt-5", "gpt-5-mini"])
    preset, key, models = llm_model.checked_models({"preset": "openai", "api_key": "sk-1"}, None, "company")
    assert (preset.id, key, models) == ("openai", "sk-1", ["gpt-5", "gpt-5-mini"])
    _listed(monkeypatch, [])
    with pytest.raises(HTTPException, match="no chat models"):
        llm_model.checked_models({"preset": "openai", "api_key": "sk-1"}, None, "company")


def test_a_blank_key_reuses_the_saved_one_only_on_the_same_provider(monkeypatch):
    _listed(monkeypatch, ["gpt-5"])
    saved = OrgModel(model="gpt-5", api_key="sk-saved", base_url="", preset="openai", label="", version="1")
    _, key, _ = llm_model.checked_models({"preset": "openai"}, saved, "company")
    assert key == "sk-saved"
    with pytest.raises(HTTPException, match="Paste the API key"):
        llm_model.checked_models({"preset": "groq"}, saved, "company")


def test_a_provider_without_a_list_tests_each_typed_model_at_once(monkeypatch):
    def unavailable(preset, key):
        raise org_model.ModelListUnavailable("no list")

    monkeypatch.setattr(org_model, "list_provider_models", unavailable)
    probed = []
    monkeypatch.setattr(llm_model, "_probe", lambda preset, model, key, billing="company": probed.append(model))
    assert llm_model.checked_models({"preset": "cohere", "api_key": "k"}, None, "company") == "no list"
    _, _, models = llm_model.checked_models(
        {"preset": "cohere", "api_key": "k", "models": ["command-a", "command-r"]}, None, "company")
    assert models == ["command-a", "command-r"] and sorted(probed) == ["command-a", "command-r"]


def test_every_offered_model_routes_on_the_company_key_and_no_other(monkeypatch):
    from app.llm import routed

    org = OrgModel(model="gpt-5", api_key="sk", base_url="https://api.openai.com/v1", preset="openai",
                   label="", version="1", models=("gpt-5", "gpt-5-mini"))
    monkeypatch.setattr(org_model, "get_org_model", lambda org_id: org)
    provider = routed.RoutedLLMProvider.__new__(routed.RoutedLLMProvider)
    provider._clients, provider._custom_timeout = {}, 30.0
    client = provider._org_client("o1", "gpt-5-mini")
    assert client.model == "gpt-5-mini" and client.billing == "company"
    with pytest.raises(ConfigurationError):
        provider._org_client("o1", "gpt-6")


def test_an_old_row_offers_its_one_model():
    assert OrgModel(model="gpt-5", api_key="", base_url="", preset="openai", label="", version="1").models == ("gpt-5",)


def test_a_model_that_cannot_do_this_mode_says_pick_another():
    from app.api import actions, chat_stream

    tools = LLMProviderError("Error code: 400 - tools are not supported for this model")
    assert "Pick another model" in chat_stream._user_facing_llm_error(tools)
    assert actions._model_down(tools) == actions._NO_TOOLS
    assert "couldn't reach" in chat_stream._user_facing_llm_error(LLMProviderError("Error code: 500 - boom"))


def test_the_model_page_routes_exist():
    # 0e985da dropped GET "" and GET "/presets": the page showed "Not Found" and no providers.
    from app.api.llm_model import router

    have = {(m, r.path) for r in router.routes for m in r.methods}
    for need in [("GET", "/admin/llm-model"), ("GET", "/admin/llm-model/presets"),
                 ("PUT", "/admin/llm-model"), ("DELETE", "/admin/llm-model"),
                 ("GET", "/admin/llm-model/limits"), ("PUT", "/admin/llm-model/limits"),
                 ("PUT", "/admin/llm-model/offered")]:
        assert need in have, need


# --- an admin picks which of the key's models are in the chat menu ------------------

def test_only_the_models_turned_on_are_offered_anywhere():
    # _models_of feeds the menu, offers() and routing alike.
    assert org_model._models_of("a", {"models": ["a", "b", "c"], "offered": ["c", "a"]}) == ("a", "c")
    assert org_model._models_of("a", {"models": ["a", "b"]}) == ("a", "b")  # no choice stored: all
    assert org_model._models_of("a", {"models": ["a", "b"], "offered": []}) == ()


def test_none_turned_on_routes_nothing(monkeypatch):
    # An empty choice must not fall back to the row's first model.
    from app.llm import routed

    org = OrgModel(model="a", api_key="sk", base_url="https://x/v1", preset="openai",
                   label="", version="1", models=())
    monkeypatch.setattr(org_model, "get_org_model", lambda org_id: org)
    provider = routed.RoutedLLMProvider.__new__(routed.RoutedLLMProvider)
    provider._clients, provider._custom_timeout = {}, 30.0
    with pytest.raises(ConfigurationError):
        provider._org_client("o1", "a")


def test_a_short_list_starts_on_a_long_one_off_and_a_refresh_keeps_the_choice():
    few = [f"m{i}" for i in range(org_model.ALL_ON_UP_TO)]
    many = [f"m{i}" for i in range(org_model.ALL_ON_UP_TO + 1)]
    assert org_model.first_offered(few, {}, "openai") == few
    assert org_model.first_offered(many, {}, "openrouter") == []
    before = {"preset": "openrouter", "offered": ["m1", "gone"]}
    assert org_model.first_offered(many, before, "openrouter") == ["m1"]  # new ones start off
    assert org_model.first_offered(few, before, "openai") == few  # another provider: its own default


class _Admin:
    org_id, user_id = "org", "u"


def _stored(monkeypatch, config):
    box = {"config": config}
    monkeypatch.setattr(llm_model, "get_connection_config", lambda org, provider: box["config"])
    monkeypatch.setattr(llm_model, "set_connection_config",
                        lambda org, provider, cfg: box.update(config=cfg))
    monkeypatch.setattr(org_model, "get_org_model_summary", lambda org: dict(box["config"]))
    return box


def test_turning_models_on_checks_the_ids(monkeypatch):
    box = _stored(monkeypatch, {"preset": "openai", "models": ["a", "b"], "key_tail": "1234"})
    llm_model.put_offered({"offered": ["b"]}, _Admin())
    assert box["config"] == {"preset": "openai", "models": ["a", "b"], "key_tail": "1234", "offered": ["b"]}
    with pytest.raises(HTTPException, match="not on this key"):
        llm_model.put_offered({"offered": ["zzz"]}, _Admin())
    llm_model.put_offered({"offered": []}, _Admin())  # all off is allowed
    assert box["config"]["offered"] == []


def test_a_refresh_saves_the_kept_choice(monkeypatch):
    box = _stored(monkeypatch, {"preset": "openai", "models": ["a", "b"], "offered": ["b"]})
    monkeypatch.setattr(org_model, "get_org_model", lambda org: None)
    monkeypatch.setattr(llm_model, "checked_models",
                        lambda payload, saved, billing: (get_preset("openai"), "sk-9999", ["a", "b", "d"]))
    monkeypatch.setattr(llm_model, "save_connection", lambda *a, **k: None)
    llm_model.put_model({"preset": "openai"}, _Admin())
    assert box["config"]["models"] == ["a", "b", "d"] and box["config"]["offered"] == ["b"]


def test_the_chat_menu_holds_at_most_max_offered_models(monkeypatch):
    """"Turn on all" on a 400-model key must not put 400 rows in everyone's menu:
    the save is refused, and a row stored before the cap offers only the first ones."""
    many = [f"m{i}" for i in range(org_model.MAX_OFFERED + 5)]
    assert len(org_model._models_of("m0", {"models": many})) == org_model.MAX_OFFERED
    assert len(org_model._models_of("m0", {"models": many, "offered": many})) == org_model.MAX_OFFERED

    saved = []
    monkeypatch.setattr(llm_model, "get_connection_config", lambda org, provider: {"models": many})
    monkeypatch.setattr(llm_model, "set_connection_config", lambda org, provider, config: saved.append(config))
    session = type("S", (), {"org_id": "org-cap"})()
    with pytest.raises(HTTPException) as refused:
        llm_model.put_offered({"offered": many}, session=session)
    assert refused.value.status_code == 400 and str(org_model.MAX_OFFERED) in refused.value.detail
    assert saved == []


def test_perplexity_is_not_offered():
    """Its models search the web while answering: not held to the passages."""
    assert "perplexity" not in {p.id for p in org_model.PRESETS}
