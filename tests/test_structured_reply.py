"""JSON replies via one forced tool call, with a text fallback that never doubles a 429."""

from __future__ import annotations

import pytest

from app.core.exceptions import LLMProviderError
from app.llm import structured
from app.llm.base import ChatResult, ToolCall


class _LLM:
    def __init__(self, model, *, tool_reply=None, tool_error=None):
        self.model = model
        self.tool_reply = tool_reply
        self.tool_error = tool_error
        self.tool_calls = 0
        self.text_calls = 0

    def generate_with_tools(self, messages, tools=None, tool_choice=None, max_tokens=None):
        self.tool_calls += 1
        assert tool_choice == "required" and tools[0]["function"]["name"] == "reply"
        if self.tool_error:
            raise self.tool_error
        return self.tool_reply

    def generate(self, prompt, *, max_tokens=None):
        self.text_calls += 1
        return '{"kind": "text"}'


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv("LLM_STRUCTURED_REPLIES", "true")


class _BadRequest(Exception):
    status_code = 400


def _error(cause):
    try:
        raise LLMProviderError("boom", cause=cause) from cause
    except LLMProviderError as exc:
        return exc


def test_tool_arguments_are_the_reply():
    llm = _LLM("m-ok", tool_reply=ChatResult(
        text=None, tool_calls=[ToolCall(id="1", name="reply", arguments='{"kind": "chart"}')]))
    assert structured.generate_json(llm, "p", max_tokens=10) == '{"kind": "chart"}'
    assert llm.text_calls == 0


def test_a_model_without_tools_falls_back_once_and_is_remembered():
    llm = _LLM("m-no-tools", tool_error=_error(_BadRequest()))
    assert structured.generate_json(llm, "p", max_tokens=10) == '{"kind": "text"}'
    assert structured.generate_json(llm, "p", max_tokens=10) == '{"kind": "text"}'
    assert llm.tool_calls == 1 and llm.text_calls == 2


def test_a_quota_error_is_raised_never_retried_as_text():
    llm = _LLM("m-429", tool_error=_error(RuntimeError("429")))
    with pytest.raises(LLMProviderError):
        structured.generate_json(llm, "p", max_tokens=10)
    assert llm.text_calls == 0
    assert "m-429" not in structured._NO_TOOLS


def test_switched_off_it_is_plain_text(monkeypatch):
    monkeypatch.setenv("LLM_STRUCTURED_REPLIES", "false")
    llm = _LLM("m-off", tool_reply=None)
    assert structured.generate_json(llm, "p", max_tokens=10) == '{"kind": "text"}'
    assert llm.tool_calls == 0
