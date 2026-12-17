"""Single construction point for the LLM provider."""

from __future__ import annotations

from dataclasses import replace

from ..config.settings import LLMSettings
from ..privacy import build_detector
from . import adapters
from .background import CompanyKeyFirst
from .base import LLMProvider
from .masking import MaskingLLMProvider
from .routed import RoutedLLMProvider


def build_llm_provider(settings: LLMSettings | None = None) -> LLMProvider:
    """Build the main LLM provider, wrapped for per-request model selection.

    With nothing selected it delegates to the configured default. Outermost is
    identifier masking (``masking``), so no model ever sees an Aadhaar, PAN,
    card or mobile number.
    """
    settings = settings or LLMSettings.from_env()
    routed = RoutedLLMProvider(
        adapters.build_provider(
            main_endpoint(settings), timeout=settings.timeout,
            reasoning_effort=settings.reasoning_effort,
        )
    )
    return MaskingLLMProvider(routed, build_detector())


def main_endpoint(settings: LLMSettings) -> adapters.Endpoint:
    """The main model's endpoint, resolved through ``LLM_ADAPTER``."""
    return adapters.resolve(
        settings.adapter, base_url=settings.base_url, model=settings.model,
        api_key=settings.api_key,
    )


def background_endpoint(settings: LLMSettings) -> adapters.Endpoint:
    """The main endpoint and key, with ``LLM_BACKGROUND_MODEL`` (default the
    main model). One endpoint: background work is paced under its rate limit."""
    main = main_endpoint(settings)
    return replace(main, model=settings.background_model or main.model)


def build_background_llm_provider(settings: LLMSettings | None = None) -> LLMProvider:
    """Build the model for background and classification stages.

    Never wrapped for per-request model selection: ingest contextualization
    must be written by one model across a corpus. Never charged to the person
    whose question it serves (``billing="background"``); the company's daily
    count of these calls bounds it (``aux_budget``). Work done ``for_company``
    with its own key runs on that company's default model and key
    (``background.py``). Identifier masking applies.
    """
    settings = settings or LLMSettings.from_env()
    ours = adapters.build_provider(
        background_endpoint(settings), timeout=settings.timeout,
        reasoning_effort=settings.reasoning_effort, billing="background",
    )
    return MaskingLLMProvider(CompanyKeyFirst(ours, timeout=settings.timeout), build_detector())
