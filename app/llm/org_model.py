"""An org's own model: the admin brings a key, the whole org can select it.

Bring your own KEY, not your own endpoint: every base URL is a constant
here. A free-text ``base_url`` is SSRF (cloud metadata, internal network),
and the SDK follows redirects and re-resolves DNS at connect time, so a
validate-then-connect check would be a race, not a guard.

Stored as one ``oauth_connections`` row with ``provider='llm'``: the
org-wide unique index gives one model per org, and the key gets the same
encryption and org-delete cascade as OAuth tokens.

``# ponytail: presets only. Custom endpoints need the socket-level check above
— add that before adding the field, not after.``
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass

from ..core.exceptions import ConfigurationError
from ..db.connection import get_connection
from ..security.crypto import decrypt

logger = logging.getLogger(__name__)

#: ``provider`` value for the row. Not a data source: ``list_connections``
#: filters it out.
PROVIDER = "llm"


@dataclass(frozen=True)
class Preset:
    """A vendor we will talk to, with the base URL fixed by us."""

    id: str
    label: str
    base_url: str
    #: Where the admin gets a key and the model list (a wrong model id is the
    #: likeliest failure).
    models_url: str


# Every vendor here serves an OpenAI-compatible ``/chat/completions``. Absent
# on purpose: Perplexity (its models search the web while answering, so an
# answer is no longer held to the company's passages), Azure OpenAI and self-hosted/Ollama (customer-supplied host,
# the SSRF surface refused above), Bedrock and Vertex (signed requests, not
# a bearer key).
PRESETS: tuple[Preset, ...] = (
    Preset(
        id="openai",
        label="OpenAI",
        base_url="https://api.openai.com/v1",
        models_url="https://platform.openai.com/docs/models",
    ),
    Preset(
        id="anthropic",
        label="Anthropic",
        base_url="https://api.anthropic.com/v1",
        models_url="https://docs.anthropic.com/en/docs/about-claude/models",
    ),
    Preset(
        id="openrouter",
        label="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        models_url="https://openrouter.ai/models",
    ),
    Preset(
        id="nvidia",
        label="NVIDIA NIM",
        base_url="https://integrate.api.nvidia.com/v1",
        models_url="https://build.nvidia.com/models",
    ),
    Preset(
        id="groq",
        label="Groq",
        base_url="https://api.groq.com/openai/v1",
        models_url="https://console.groq.com/docs/models",
    ),
    # Gemini's OpenAI-compatibility layer really ends in `/openai/`; the native
    # `/v1beta` 404s an OpenAI client.
    Preset(
        id="google",
        label="Google Gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        models_url="https://ai.google.dev/gemini-api/docs/models",
    ),
    Preset(
        id="mistral",
        label="Mistral AI",
        base_url="https://api.mistral.ai/v1",
        models_url="https://docs.mistral.ai/getting-started/models/models_overview/",
    ),
    Preset(
        id="deepseek",
        label="DeepSeek",
        base_url="https://api.deepseek.com/v1",
        models_url="https://api-docs.deepseek.com/quick_start/pricing",
    ),
    Preset(
        id="xai",
        label="xAI (Grok)",
        base_url="https://api.x.ai/v1",
        models_url="https://docs.x.ai/docs/models",
    ),
    Preset(
        id="together",
        label="Together AI",
        base_url="https://api.together.xyz/v1",
        models_url="https://docs.together.ai/docs/serverless-models",
    ),
    Preset(
        id="fireworks",
        label="Fireworks AI",
        base_url="https://api.fireworks.ai/inference/v1",
        models_url="https://fireworks.ai/models",
    ),
    Preset(
        id="cerebras",
        label="Cerebras",
        base_url="https://api.cerebras.ai/v1",
        models_url="https://inference-docs.cerebras.ai/models/overview",
    ),
    Preset(
        id="cohere",
        label="Cohere",
        base_url="https://api.cohere.ai/compatibility/v1",
        models_url="https://docs.cohere.com/docs/models",
    ),
)

_PRESETS_BY_ID = {p.id: p for p in PRESETS}


def get_preset(preset_id: str) -> Preset:
    if preset_id not in _PRESETS_BY_ID:
        raise ConfigurationError(f"Unknown provider {preset_id!r}")
    return _PRESETS_BY_ID[preset_id]


@dataclass(frozen=True)
class OrgModel:
    """One org's configured model, with the key decrypted for use."""

    model: str
    api_key: str
    base_url: str
    preset: str
    label: str
    #: Bumped on every save; part of the client cache key so a rotated key is
    #: never served from an old client.
    version: str
    #: The models the admin turned on (may be none); ``None`` = a row from
    #: before the list, which offers its one model.
    models: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if self.models is None:
            object.__setattr__(self, "models", (self.model,))

    # Request shape is per-preset DATA (`routed._PRESET_EXTRA_BODY`), not a bool.


#: Redis key of one company's row. The value holds the key's CIPHERTEXT only.
_CACHE_PREFIX = "llmkey:"
#: Redis waits at most this long: it sits in front of every model call.
_REDIS_TIMEOUT = 0.5
#: After a Redis fault this process reads the database directly for this long,
#: so a Redis outage costs one timeout, not one per model call.
_REDIS_PAUSE_SECONDS = 30.0
_redis_clients: dict[str, object] = {}
_redis_paused_until = 0.0


def _redis():
    """``(client, ttl)``, or ``(None, 0)`` with no ``REDIS_URL``, the cache off, or
    Redis paused after a fault: then every call reads the database, as before."""
    from ..config.settings import OrgKeyCacheSettings

    settings = OrgKeyCacheSettings.from_env()
    if not settings.redis_url or settings.ttl_seconds <= 0:
        return None, 0
    if time.monotonic() < _redis_paused_until:
        return None, 0
    client = _redis_clients.get(settings.redis_url)
    if client is None:
        import redis

        client = redis.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=_REDIS_TIMEOUT,
            socket_timeout=_REDIS_TIMEOUT,
        )
        _redis_clients[settings.redis_url] = client
    return client, settings.ttl_seconds


def _redis_failed(action: str) -> None:
    """Log (never the value) and pause Redis for this process."""
    global _redis_paused_until
    _redis_paused_until = time.monotonic() + _REDIS_PAUSE_SECONDS
    logger.warning("org key cache: Redis %s failed; reading the database", action, exc_info=True)


def _read_row(org_id: str) -> tuple | None:
    """The row from the database: the source of truth. ``(model, label,
    ciphertext, config, created_epoch)``."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT external_workspace_id, external_workspace_name, "
            "access_token_encrypted, source_config, "
            "extract(epoch from created_at)::bigint "
            "FROM oauth_connections "
            "WHERE org_id = %s AND provider = %s AND workspace_id IS NULL",
            (org_id, PROVIDER),
        ).fetchone()


def _row(org_id: str) -> tuple | None:
    """This company's row, from Redis when it holds a copy, else the database
    (then copied to Redis for the TTL). "No model" is copied too: it is the
    common case, read by pacing and the background budget on every call.

    ``# ponytail: a reader that read the database just before a save may copy the
    old row after the save cleared it; the TTL bounds that staleness.``
    """
    client, ttl = _redis()
    key = _CACHE_PREFIX + org_id
    if client is not None:
        try:
            raw = client.get(key)
        except Exception:  # noqa: BLE001 - any client/server fault
            _redis_failed("read")
            client = None
        else:
            if raw is not None:
                try:
                    data = json.loads(raw)
                    row = data["row"]
                    return tuple(row) if row is not None else None
                except (ValueError, KeyError, TypeError):
                    logger.warning("org key cache: unreadable copy for %s; reading the database", org_id)

    row = _read_row(org_id)
    if client is not None:
        try:
            client.set(key, json.dumps({"row": list(row) if row else None}), ex=ttl)
        except Exception:  # noqa: BLE001
            _redis_failed("write")
    return row


def forget_org_model(org_id: str) -> None:
    """Drop the Redis copy: every write to the row calls this after it, so all
    servers read the new row on their next call. A failed delete leaves the old
    copy until its TTL, and is logged."""
    client, _ttl = _redis()
    if client is None:
        return
    try:
        client.delete(_CACHE_PREFIX + org_id)
    except Exception:  # noqa: BLE001
        _redis_failed("delete")


def get_org_model(org_id: str) -> OrgModel | None:
    """This org's configured model with the key decrypted, or ``None`` (the
    common case, not an error). The row comes from Redis or the database
    (``_row``); the key is decrypted here, on every call, never stored plain."""
    row = _row(org_id)
    if not row:
        return None

    model, label, encrypted, config, created = row
    config = config or {}
    preset_id = config.get("preset") or "openai"
    try:
        preset = get_preset(preset_id)
    except ConfigurationError:
        # A preset we no longer ship: its stored base URL cannot be vouched for.
        logger.warning("Org %s has a model on unknown preset %r", org_id, preset_id)
        return None

    return OrgModel(
        model=model,
        api_key=decrypt(encrypted),
        base_url=preset.base_url,
        preset=preset_id,
        label=label or model,
        # The upsert keeps created_at, so the ciphertext names the version too:
        # every save encrypts afresh, so a new key never reuses an old client.
        version=f"{created}-{hashlib.sha256(encrypted.encode()).hexdigest()[:12]}",
        models=_models_of(model, config),
    )


def has_own_model(org_id: str | None) -> bool:
    """Has this company saved its own model? Then Handbook restricts nothing on
    it: no daily background cap, no pacing against our key's minute window; only
    the limits its admin sets (``org_ai_limits``). A read fault reads as no, so
    our key stays protected."""
    if not org_id:
        return False
    try:
        return _row(org_id) is not None
    except Exception:  # noqa: BLE001
        logger.warning("could not read whether org %s has its own model", org_id, exc_info=True)
        return False


def get_org_model_summary(org_id: str) -> dict | None:
    """What the admin page shows. **Never decrypts, never returns the key**, so
    the display path cannot leak one."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT external_workspace_id, external_workspace_name, "
            "source_config, created_at "
            "FROM oauth_connections "
            "WHERE org_id = %s AND provider = %s AND workspace_id IS NULL",
            (org_id, PROVIDER),
        ).fetchone()
    if not row:
        return None

    model, label, config, created = row
    config = config or {}
    preset = _PRESETS_BY_ID.get(config.get("preset") or "")
    return {
        "model": model,
        # Turned on: the chat menu. ``listed``: everything the key offers.
        "models": list(_models_of(model, config)),
        "listed": _listed(model, config),
        "max_offered": MAX_OFFERED,
        "label": label or model,
        "preset": config.get("preset"),
        "preset_label": preset.label if preset else config.get("preset"),
        "key_tail": config.get("key_tail"),
        # Dated and past-tense: a snapshot from save time, not a live health check.
        "checked_at": config.get("checked_at"),
        "saved_at": created.isoformat() if created else None,
    }


def delete_org_model(org_id: str) -> None:
    """Remove this org's model. Idempotent — deleting nothing is not an error."""
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM oauth_connections "
            "WHERE org_id = %s AND provider = %s AND workspace_id IS NULL",
            (org_id, PROVIDER),
        )
    forget_org_model(org_id)


#: At most this many company models are in the chat menu: past it the menu is a
#: list nobody reads, and "Turn on all" on OpenRouter (400+) would put them all there.
MAX_OFFERED = 20

#: A key listing at most this many models offers them all at first; a longer
#: list offers none until the admin turns some on.
ALL_ON_UP_TO = MAX_OFFERED


def _listed(model: str, config: dict) -> list[str]:
    """Every chat model the key lists; a row saved before the list is its one model."""
    return list(config.get("models") or [model])


def _models_of(model: str, config: dict) -> tuple[str, ...]:
    """The models the admin turned on (``offered``); a row with no choice
    stored offers every listed one. Every path that offers or routes a company
    model reads this, so a model that is off cannot be used in any mode."""
    listed = _listed(model, config)
    if "offered" not in config:
        return tuple(listed[:MAX_OFFERED])
    on = set(config["offered"] or ())
    # A row saved before the cap keeps its first MAX_OFFERED: the menu and routing agree.
    return tuple(m for m in listed if m in on)[:MAX_OFFERED]


def first_offered(models: list[str], before: dict, preset: str) -> list[str]:
    """What a save turns on. The same provider keeps the admin's choice (a model
    new to the list starts off, so the menu never grows behind their back);
    otherwise a short list is all on and a long one all off."""
    if before.get("preset") == preset and "offered" in before:
        kept = set(before["offered"] or ())
        return [m for m in models if m in kept]
    return list(models) if len(models) <= ALL_ON_UP_TO else []


def offers(org_id: str, model: str | None) -> bool:
    """True only for one of THIS org's offered model ids."""
    if not model:
        return False
    summary = get_org_model_summary(org_id)
    return bool(summary and model in summary["models"])


class ModelListUnavailable(ConfigurationError):
    """The provider has no model list for this key: the admin types the ID."""


#: Model ids naming what is not a chat model. Format, not intent: a vendor's
#: list mixes in embedding, speech and image models nobody can chat with.
_NOT_CHAT = ("embed", "tts", "whisper", "dall-e", "transcribe", "moderation", "rerank",
             "image", "-audio", "realtime", "speech", "davinci", "babbage", "sora", "guard")
#: Far more than any provider lists; a bound, not a filter.
MAX_LISTED_MODELS = 1000
LIST_TIMEOUT = 15.0


def list_provider_models(preset: Preset, api_key: str) -> list[str]:
    """Every chat model this key can use, sorted. One request, no tokens spent:
    it also proves the key works. Raises ``ConfigurationError`` with the
    provider's reason (a refused key and an unreachable provider need
    different fixes)."""
    import httpx

    if preset.id == "anthropic":
        # Anthropic lists models on its own API, not the OpenAI-compatible one.
        url, headers = "https://api.anthropic.com/v1/models?limit=1000", {
            "x-api-key": api_key, "anthropic-version": "2023-06-01"}
    else:
        url, headers = preset.base_url.rstrip("/") + "/models", {"Authorization": f"Bearer {api_key}"}
    try:
        response = httpx.get(url, headers=headers, timeout=LIST_TIMEOUT)
    except httpx.HTTPError as exc:
        raise ConfigurationError(f"Couldn't reach {preset.label}. Please try again.", cause=exc) from exc
    if response.status_code in (401, 403):
        raise ConfigurationError(f"{preset.label} refused this API key. Check it and paste it again.")
    if response.status_code >= 400:
        raise ModelListUnavailable(
            f"{preset.label} couldn't list models ({response.status_code}). "
            "Type the model ID instead.")
    try:
        body = response.json()
        rows = body.get("data") if isinstance(body, dict) else body
        ids = {str(r.get("id") or "").removeprefix("models/") for r in rows or [] if isinstance(r, dict)}
    except (ValueError, AttributeError) as exc:
        raise ModelListUnavailable(f"{preset.label} sent a model list we couldn't read. "
                                 "Type the model ID instead.", cause=exc) from exc
    chat = sorted(i for i in ids if i and not any(w in i.lower() for w in _NOT_CHAT))
    return chat[:MAX_LISTED_MODELS]
