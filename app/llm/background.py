"""Background work for a company runs on that company's own key when it has one.

A company that saved its own model (Admin > Model) pays its provider for its
own work: the follow-up rewrite, the audit, context lines, figures, gap topics,
reports. Those calls go to its admin's default model on its key; a company
without a key uses ours. Either way nobody is charged (``billing="background"``),
the company's ``AUX_DAILY_CALLS`` still bounds them, and they are still paced.

The company is named where the work is done (``for_company``), never guessed:
the provider is shared by every company in the process.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar

from .base import ChatResult, LLMProvider

logger = logging.getLogger(__name__)

_COMPANY: ContextVar[str | None] = ContextVar("background_company", default=None)


@contextmanager
def for_company(org_id: str | None):
    """Background calls inside this block are that company's work."""
    token = _COMPANY.set(org_id)
    try:
        yield
    finally:
        _COMPANY.reset(token)


class CompanyKeyFirst(LLMProvider):
    """Our background client, or the company's default model on its own key."""

    def __init__(self, ours: LLMProvider, *, timeout: float) -> None:
        self._ours = ours
        self._timeout = timeout
        #: By (org, model, key version): a rotated key never uses an old client.
        self._clients: dict[tuple[str, str, str], LLMProvider] = {}

    def __getattr__(self, name: str):
        return getattr(self._ours, name)

    def active(self) -> LLMProvider:
        org_id = _COMPANY.get()
        if not org_id:
            return self._ours
        from .org_model import get_org_model

        try:
            org = get_org_model(org_id)
        except Exception:  # noqa: BLE001 - the work is still done, on our key
            logger.warning("background: could not read the company's model", exc_info=True)
            return self._ours
        if org is None:
            return self._ours
        key = (org_id, org.model, org.version)
        client = self._clients.get(key)
        if client is None:
            from .openai_provider import OpenAICompatProvider
            from .routed import preset_extra_body

            extra_body, optional = preset_extra_body(org.preset, org.model)
            client = OpenAICompatProvider(
                model=org.model, api_key=org.api_key, base_url=org.base_url,
                timeout=self._timeout, extra_body=extra_body,
                extra_body_optional=optional, billing="background", paced=False,
            )
            # A rotated key retires the old client (dropped; collected when unused).
            for old in [k for k in list(self._clients) if k[0] == org_id and k != key]:
                self._clients.pop(old, None)
            self._clients[key] = client
        return client

    def generate(self, prompt: str, *, max_tokens: int | None = None) -> str:
        active = self.active()
        try:
            return active.generate(prompt, max_tokens=max_tokens)
        finally:
            # From the client that answered: a cut reply must read as cut.
            self.last_truncated = bool(getattr(active, "last_truncated", False))

    def generate_with_tools(self, messages: list[dict], tools: list[dict] | None = None,
                            tool_choice: str | None = None, timeout: float | None = None,
                            max_tokens: int | None = None) -> ChatResult:
        active = self.active()
        try:
            return active.generate_with_tools(
                messages, tools=tools, tool_choice=tool_choice, timeout=timeout,
                max_tokens=max_tokens)
        finally:
            self.last_truncated = bool(getattr(active, "last_truncated", False))
