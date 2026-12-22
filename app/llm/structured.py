"""A JSON reply through one forced tool call, so the API returns the object whole.

Free-text JSON from a weaker model arrives wrapped in prose, cut mid-object, or
malformed; a forced tool call makes the endpoint hand back arguments as JSON. The
schema is an open object: the prompt still says which fields, and every caller's
own parser and checks run unchanged on the returned string. A model or endpoint
without tool calling falls back to plain ``generate`` and is remembered, so it
pays the failed request once per process, not per question.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

_TOOL_NAME = "reply"
_TOOL = {
    "type": "function",
    "function": {
        "name": _TOOL_NAME,
        "description": "Your reply: the JSON object the instructions ask for.",
        "parameters": {"type": "object", "additionalProperties": True},
    },
}

#: Models whose endpoint refused a forced tool call (process lifetime).
_NO_TOOLS: set[str] = set()


def _refuses_tools(exc: BaseException) -> bool:
    """No tool calling here (a provider without it, or the endpoint's 400)."""
    if isinstance(exc, NotImplementedError):
        return True
    from ..core.exceptions import ConfigurationError

    if isinstance(exc, ConfigurationError):
        return True
    return getattr(exc.__cause__, "status_code", None) == 400


def generate_json(llm, prompt: str, *, max_tokens: int) -> str:
    """The model's JSON reply as a string; plain ``generate`` when tools fail."""
    from ..config.settings import LLMSettings

    model = str(getattr(llm, "model", "") or "")
    if (
        LLMSettings.from_env().structured_replies
        and model not in _NO_TOOLS
        and hasattr(llm, "generate_with_tools")
    ):
        try:
            result = llm.generate_with_tools(
                [{"role": "user", "content": prompt}],
                tools=[_TOOL], tool_choice="required", max_tokens=max_tokens,
            )
            calls = [c for c in result.tool_calls if c.name == _TOOL_NAME]
            if calls and calls[0].arguments:
                return calls[0].arguments
            # Answered in text instead: that text is the reply.
            if result.text:
                return result.text
        except Exception as exc:  # noqa: BLE001
            if not _refuses_tools(exc):
                raise  # a 429, timeout or outage: no second request into it
            logger.info("llm.structured_fallback model=%s", model or "unknown")
            if model:
                _NO_TOOLS.add(model)
    return llm.generate(prompt, max_tokens=max_tokens)
