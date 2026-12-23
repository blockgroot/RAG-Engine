"""Model endpoints and the model-backed ingest and query steps."""

from __future__ import annotations

import os
from dataclasses import dataclass

from ._env import _env_positive_int, env_bool

DEFAULT_TIMEOUT = 60.0

DEFAULT_EMBEDDING_DIM = 1024

# Groq's OpenAI-compatible endpoint, a second selectable backend.
DEFAULT_GROQ_BASE_URL = "https://api.groq.com/openai/v1"


@dataclass(frozen=True)
class LLMSettings:
    """LLM provider configuration."""

    model: str | None
    api_key: str | None
    base_url: str | None
    timeout: float = DEFAULT_TIMEOUT
    #: The model background work (contextualizing, rewrite, audit, figure reading,
    #: topic grouping) uses, on the MAIN endpoint and key; ``None`` = ``model``.
    #: There is no second endpoint: one key, one rate limit, paced (``pacing.py``).
    background_model: str | None = None
    #: The provider serving the model, from a fixed list (``app/llm/adapters.py``),
    #: which owns the base URL. ``None`` = legacy: ``LLM_BASE_URL`` as-is, with a
    #: startup warning.
    adapter: str | None = None
    #: Boot-time config check (``scripts/check_llm_config.py``): ``strict`` refuses
    #: a provably wrong config, ``warn`` logs, ``off`` skips. An unreachable model
    #: list never fails.
    config_check: str = "strict"
    #: Sent as ``reasoning_effort`` (``low``, ``none``...) so a reasoning model does
    #: not spend a short call's cap thinking. Dropped where refused.
    reasoning_effort: str | None = None
    #: Whether Handbook answers on its OWN key when a company and a person have
    #: added none. On for the pilot and self-hosted copies; off in a release where
    #: each company brings its model (then nothing falls back to ours).
    handbook_model: bool = True
    #: Whether a person may add their OWN key (Account › Your own model). Off by
    #: default: a saved key is then unused and its routes answer 404.
    own_keys: bool = False
    #: JSON replies (the chart spec) asked through one forced tool call
    #: (``llm/structured.py``). Off by default: turn on when chart replies are
    #: seen failing to parse, or for a weaker model on a company's own key.
    structured_replies: bool = False

    @classmethod
    def from_env(cls) -> "LLMSettings":
        check = (os.getenv("LLM_CONFIG_CHECK") or "strict").strip().lower()
        return cls(
            model=os.getenv("LLM_MODEL"),
            api_key=os.getenv("LLM_API_KEY"),
            base_url=os.getenv("LLM_BASE_URL"),
            timeout=float(os.getenv("LLM_TIMEOUT") or cls.timeout),
            background_model=os.getenv("LLM_BACKGROUND_MODEL") or None,
            adapter=(os.getenv("LLM_ADAPTER") or "").strip().lower() or None,
            config_check=check if check in ("strict", "warn", "off") else "strict",
            reasoning_effort=(os.getenv("LLM_REASONING_EFFORT") or "").strip().lower() or None,
            handbook_model=env_bool("HANDBOOK_MODEL_ENABLED", cls.handbook_model),
            own_keys=env_bool("OWN_KEYS_ENABLED", cls.own_keys),
            structured_replies=env_bool("LLM_STRUCTURED_REPLIES", cls.structured_replies),
        )


@dataclass(frozen=True)
class OpenRouterSettings:
    """Credentials for user-selectable OpenRouter models.

    Apart from ``LLMSettings`` (the default): with no key here the picker is
    simply empty.
    """

    api_key: str | None
    # OpenRouter's OpenAI-compatible endpoint (Multi-Model Selection).
    base_url: str = "https://openrouter.ai/api/v1"
    timeout: float = DEFAULT_TIMEOUT
    #: Sent to OpenRouter for app attribution; optional, purely cosmetic.
    referer: str | None = None
    title: str | None = None

    @property
    def enabled(self) -> bool:
        """No key = no selectable models. The dropdown hides itself."""
        return bool(self.api_key)

    @classmethod
    def from_env(cls) -> "OpenRouterSettings":
        return cls(
            api_key=os.getenv("OPENROUTER_API_KEY") or None,
            base_url=os.getenv("OPENROUTER_BASE_URL") or cls.base_url,
            timeout=float(os.getenv("OPENROUTER_TIMEOUT") or cls.timeout),
            referer=os.getenv("OPENROUTER_REFERER") or None,
            title=os.getenv("OPENROUTER_TITLE") or None,
        )


@dataclass(frozen=True)
class GroqSettings:
    """Credentials for Groq-hosted selectable models.

    Its own account and quota, so one exhausted provider does not empty the
    picker. Groq does not train on inputs, so no routing preferences are sent.
    """

    api_key: str | None
    base_url: str = DEFAULT_GROQ_BASE_URL
    timeout: float = DEFAULT_TIMEOUT

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    @classmethod
    def from_env(cls) -> "GroqSettings":
        return cls(
            api_key=os.getenv("GROQ_API_KEY") or None,
            base_url=os.getenv("GROQ_BASE_URL") or cls.base_url,
            timeout=float(os.getenv("GROQ_TIMEOUT") or cls.timeout),
        )


@dataclass(frozen=True)
class ClaudeSettings:
    """Credentials for the Claude models in the picker (``catalog.CLAUDE_MODELS``).

    ``CLAUDE_API_KEY``, else ``LLM_API_KEY`` when the default is already Claude
    (``LLM_ADAPTER=anthropic``): one key, one credit.
    """

    api_key: str | None
    base_url: str = "https://api.anthropic.com/v1"
    timeout: float = DEFAULT_TIMEOUT

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    @classmethod
    def from_env(cls) -> "ClaudeSettings":
        adapter = (os.getenv("LLM_ADAPTER") or "").strip().lower()
        main_key = os.getenv("LLM_API_KEY") if adapter in ("anthropic", "claude") else None
        return cls(
            api_key=os.getenv("CLAUDE_API_KEY") or main_key or None,
            timeout=float(os.getenv("LLM_TIMEOUT") or cls.timeout),
        )


@dataclass(frozen=True)
class OllamaSettings:
    """Credentials for Ollama Cloud selectable models; its own account and quota.

    Reasoning is kept low or off per model (``app/llm/catalog.py``).
    """

    api_key: str | None
    base_url: str = "https://ollama.com/v1"
    timeout: float = DEFAULT_TIMEOUT

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    @classmethod
    def from_env(cls) -> "OllamaSettings":
        return cls(
            api_key=os.getenv("OLLAMA_API_KEY") or None,
            base_url=os.getenv("OLLAMA_BASE_URL") or cls.base_url,
            timeout=float(os.getenv("OLLAMA_TIMEOUT") or cls.timeout),
        )


@dataclass(frozen=True)
class GeminiSettings:
    """Credentials for a selectable Gemini model (``catalog.GEMINI_MODELS``,
    none offered now; background work uses the main endpoint, not this)."""

    api_key: str | None
    base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    timeout: float = DEFAULT_TIMEOUT

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    @classmethod
    def from_env(cls) -> "GeminiSettings":
        return cls(
            api_key=os.getenv("GEMINI_API_KEY") or None,
            base_url=os.getenv("GEMINI_BASE_URL") or cls.base_url,
            timeout=float(os.getenv("GEMINI_TIMEOUT") or cls.timeout),
        )


@dataclass(frozen=True)
class EmbeddingSettings:
    """Embedding provider configuration."""

    backend: str
    model: str | None
    device: str | None
    api_key: str | None
    base_url: str | None
    timeout: float = DEFAULT_TIMEOUT
    batch_size: int = 16
    #: Size to ask a remote model for (EMBEDDING_SEND_DIMENSIONS=true), so a model
    #: of another natural size fits the database. Off: unsupported providers reject it.
    dimensions: int | None = None

    @classmethod
    def from_env(cls) -> "EmbeddingSettings":
        return cls(
            dimensions=(
                int(os.getenv("EMBEDDING_DIM") or DEFAULT_EMBEDDING_DIM)
                if env_bool("EMBEDDING_SEND_DIMENSIONS", False)
                else None
            ),
            backend=(os.getenv("EMBEDDING_BACKEND") or "local").lower(),
            model=os.getenv("EMBEDDING_MODEL") or "BAAI/bge-m3",
            device=os.getenv("EMBEDDING_DEVICE") or None,
            api_key=os.getenv("EMBEDDING_API_KEY"),
            base_url=os.getenv("EMBEDDING_BASE_URL"),
            timeout=float(os.getenv("EMBEDDING_TIMEOUT") or cls.timeout),
            batch_size=max(
                1, int(os.getenv("EMBED_BATCH_SIZE") or cls.batch_size)
            ),
        )


@dataclass(frozen=True)
class DecomposeSettings:
    """Compound-question decomposition before retrieval.

    A heuristic spots multi-ask questions; only then the model splits them.
    Each part is retrieved; pools are merged and reranked.
    """

    enabled: bool = True

    @classmethod
    def from_env(cls) -> "DecomposeSettings":
        return cls(
            enabled=env_bool("DECOMPOSE_ENABLED", cls.enabled),
        )


@dataclass(frozen=True)
class ContextualSettings:
    """Ingest-time contextual retrieval settings."""

    enabled: bool = True
    defer: bool = True
    concurrency: int = 2
    max_chunks: int = 200
    hypothetical_questions: bool = True
    #: Chunks per model call: the document goes once per batch, not per chunk.
    batch_size: int = 16
    #: A document of fewer chunks is not contextualized: each chunk is most of the
    #: document already, so the call adds little (most Slack threads, Linear issues).
    min_chunks: int = 3

    @classmethod
    def from_env(cls) -> "ContextualSettings":
        return cls(
            enabled=env_bool("INGEST_CONTEXTUAL_ENABLED", cls.enabled),
            defer=env_bool("INGEST_CONTEXTUAL_DEFER", cls.defer),
            concurrency=_env_positive_int(
                "INGEST_CONTEXTUAL_CONCURRENCY", cls.concurrency
            ),
            max_chunks=_env_positive_int(
                "INGEST_CONTEXTUAL_MAX_CHUNKS", cls.max_chunks
            ),
            hypothetical_questions=env_bool(
                "INGEST_HYPOTHETICAL_QUESTIONS_ENABLED",
                cls.hypothetical_questions,
            ),
            batch_size=_env_positive_int("INGEST_CONTEXTUAL_BATCH_SIZE", cls.batch_size),
            min_chunks=_env_positive_int("INGEST_CONTEXTUAL_MIN_CHUNKS", cls.min_chunks),
        )


@dataclass(frozen=True)
class KeywordExtractionSettings:
    """Keyword-extraction settings for ingest-time chunk enrichment."""

    enabled: bool = True
    top_n: int = 6

    @classmethod
    def from_env(cls) -> "KeywordExtractionSettings":
        return cls(
            enabled=env_bool("INGEST_KEYWORDS_ENABLED", cls.enabled),
            top_n=_env_positive_int("INGEST_KEYWORDS_TOP_N", cls.top_n),
        )


@dataclass(frozen=True)
class RerankerSettings:
    """Cross-encoder reranker config.

    - ``backend``: ``local`` (in-process CrossEncoder) or ``remote``
    (Jina-compatible ``/v1/rerank``) for hosts without the RAM.
    - ``api_key``/``base_url``: remote only; fall back to the embedding key and
    URL, then Jina's endpoint.
    """

    backend: str = "local"
    model: str = "BAAI/bge-reranker-v2-m3"
    device: str | None = None
    api_key: str | None = None
    base_url: str | None = None
    timeout: float = DEFAULT_TIMEOUT

    @classmethod
    def from_env(cls) -> "RerankerSettings":
        backend = (os.getenv("RERANKER_BACKEND") or "local").lower()
        default_model = (
            "jina-reranker-v3" if backend == "remote" else cls.model
        )
        api_key = os.getenv("RERANKER_API_KEY") or os.getenv("EMBEDDING_API_KEY")
        base_url = (
            os.getenv("RERANKER_BASE_URL")
            or os.getenv("EMBEDDING_BASE_URL")
            or ("https://api.jina.ai/v1" if backend == "remote" else None)
        )
        return cls(
            backend=backend,
            model=os.getenv("RERANKER_MODEL") or default_model,
            device=os.getenv("RERANKER_DEVICE") or None,
            api_key=api_key,
            base_url=base_url,
            timeout=float(os.getenv("RERANKER_TIMEOUT") or cls.timeout),
        )


@dataclass(frozen=True)
class LLMPacingSettings:
    """How much of the LLM rate limit background work may use."""

    enabled: bool = True
    # LLM request pacing. When the aux model shares the main key, background
    # work and live questions share one rate limit. reserve_rpm is never used by
    # background work, so it stays free for people; interactive calls are never
    # throttled. Raise max_rpm for a paid tier; LLM_PACING_ENABLED=false only for
    # an endpoint with no real limit.
    max_rpm: int = 15
    reserve_rpm: int = 5
    #: How long a background call waits for a slot before degrading (a wedged
    #: ingest is worse than a chunk without its context prefix).
    max_wait_seconds: float = 45.0
    #: Background-model calls a company may make in a rolling day (we pay for
    #: them); past it the work waits for a later sync. 0 = no cap.
    aux_daily_calls: int = 500

    @classmethod
    def from_env(cls) -> "LLMPacingSettings":
        max_rpm = int(os.getenv("LLM_MAX_RPM") or cls.max_rpm)
        reserve = int(os.getenv("LLM_RESERVE_RPM") or cls.reserve_rpm)
        # A reserve at or above the limit would starve background work
        # completely and silently; clamp so at least one slot remains.
        reserve = max(0, min(reserve, max(0, max_rpm - 1)))
        return cls(
            enabled=env_bool("LLM_PACING_ENABLED", True),
            max_rpm=max_rpm,
            reserve_rpm=reserve,
            aux_daily_calls=max(0, int(os.getenv("AUX_DAILY_CALLS") or cls.aux_daily_calls)),
            max_wait_seconds=float(
                os.getenv("LLM_PACING_MAX_WAIT_SECONDS")
                or cls.max_wait_seconds
            ),
        )
