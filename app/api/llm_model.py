"""Admin routes for the org's own model (the "Model" tab).

The API key is write-only: ``PUT`` takes one, no route returns one, and the
display path uses ``get_org_model_summary``, which cannot decrypt.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException

from ..auth.base import OAuthTokens
from ..auth.credentials import get_connection_config, save_connection, set_connection_config
from ..config.settings import RagSettings
from ..core.exceptions import LLMProviderError, LLMRateLimitError, ProviderError
from ..llm import org_model
from ..llm.openai_provider import OpenAICompatProvider
from ..llm.routed import preset_extra_body
from .deps import SessionClaims, require_admin
from .validation import bounded

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/llm-model", tags=["admin"])

MAX_MODEL_CHARS = 200
MAX_KEY_CHARS = 400

#: One probe call with ``max_retries=0``: "did I type the key and model id
#: right?". 30s fits a healthy answer at RAG_MAX_ANSWER_TOKENS and still fails
#: a broken one promptly. A model that hangs is a missing request field, not a
#: timeout to raise.
PROBE_TIMEOUT = 30.0
PROBE_PROMPT = "Reply with the single word: ready"


def _probe(preset: org_model.Preset, model: str, api_key: str, billing: str = "company") -> None:
    """Call the endpoint once; raise ``HTTPException`` with the provider's own text.

    401 (key), 404 (model id) and a connection failure need different fixes.
    """
    # The same per-preset request fields chat sends, including whether each may
    # be dropped on a 400, so the probe tests the production request.
    extra_body, extra_optional = preset_extra_body(preset.id, model)
    client = OpenAICompatProvider(
        model=model,
        api_key=api_key,
        base_url=preset.base_url,
        timeout=PROBE_TIMEOUT,
        max_retries=0,
        extra_body=extra_body,
        extra_body_optional=extra_optional,
        billing=billing,  # their key: never counted against our limits
    )
    # Production's answer cap: a reasoning model can spend a tiny cap and return
    # empty, and an unbounded one would pass a model that fails in production.
    max_tokens = RagSettings.from_env().max_answer_tokens

    try:
        client.generate(PROBE_PROMPT, max_tokens=max_tokens)
    except LLMRateLimitError as exc:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{preset.label} rate-limited the test ({exc}). The key and model "
                "look reachable — wait a moment and try again."
            ),
        )
    except LLMProviderError as exc:
        detail = str(exc)
        if "timed out" in detail:
            # A timeout says nothing about whether the key or the id is right,
            # so do not let it read as "rejected".
            detail = (
                f"{preset.label} did not answer within {PROBE_TIMEOUT:.0f}s. The model "
                "may be cold-starting or under load — try again. If it keeps timing "
                "out, this model is likely too slow to answer chat questions."
            )
        else:
            detail = f"{preset.label} rejected it: {detail}"
        raise HTTPException(status_code=400, detail=detail)
    except ProviderError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("")
def get_model(session: SessionClaims = Depends(require_admin)):
    """The saved model, or ``{"model": null}``. Never includes the key."""
    return {"model": org_model.get_org_model_summary(session.org_id)}


@router.get("/presets")
def list_presets(session: SessionClaims = Depends(require_admin)):
    """The providers we will talk to; the Model page's dropdown."""
    return {"presets": [{"id": p.id, "label": p.label, "models_url": p.models_url}
                        for p in org_model.PRESETS]}


@router.put("")
def put_model(payload: dict, session: SessionClaims = Depends(require_admin)):
    """Save the key and every model it lists. No test answer per model: a
    model that cannot chart or call tools says so when it is used. A provider
    with no list answers ``type_ids`` (nothing saved) until IDs are typed."""
    checked = checked_models(payload, org_model.get_org_model(session.org_id), "company")
    if isinstance(checked, str):
        return {"model": None, "type_ids": checked}
    preset, api_key, models = checked

    from datetime import datetime, timezone

    before = get_connection_config(session.org_id, org_model.PROVIDER) or {}
    offered = org_model.first_offered(models, before, preset.id)

    save_connection(
        session.org_id,
        org_model.PROVIDER,
        OAuthTokens(
            access_token=api_key,
            refresh_token=None,
            expires_at=None,
            external_workspace_id=models[0],
            external_workspace_name=f"{models[0]} (company)",
        ),
        connected_by_user_id=session.user_id,
    )
    set_connection_config(
        session.org_id,
        org_model.PROVIDER,
        {
            "preset": preset.id,
            "models": models,
            "offered": offered,
            # Last 4 only. Enough for an admin to recognise which key is in
            # place; useless to anyone who reads it.
            "key_tail": api_key[-4:],
            "checked_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    return {"model": org_model.get_org_model_summary(session.org_id)}


@router.put("/offered")
def put_offered(payload: dict, session: SessionClaims = Depends(require_admin)):
    """Which of the key's models are in the chat menu: ``{"offered": [ids]}``,
    the whole set. Only ids the key lists, at most ``MAX_OFFERED``; none is
    allowed (the key stays connected, nobody can pick it)."""
    config = get_connection_config(session.org_id, org_model.PROVIDER)
    if not config:
        raise HTTPException(status_code=404, detail="No company model is connected.")
    raw = payload.get("offered")
    if not isinstance(raw, list) or not all(isinstance(m, str) for m in raw):
        raise HTTPException(status_code=400, detail="offered must be a list of model IDs.")
    listed = config.get("models") or []
    offered = list(dict.fromkeys(raw))
    if any(m not in listed for m in offered):
        raise HTTPException(status_code=400, detail="That model is not on this key's list.")
    if len(offered) > org_model.MAX_OFFERED:
        raise HTTPException(
            status_code=400,
            detail=f"The chat menu holds at most {org_model.MAX_OFFERED} models. Turn some off first.",
        )
    set_connection_config(session.org_id, org_model.PROVIDER, {**config, "offered": offered})
    return {"model": org_model.get_org_model_summary(session.org_id)}


@router.delete("", status_code=204)
def delete_model(session: SessionClaims = Depends(require_admin)):
    """Remove the model. Members fall back to the built-in list immediately."""
    org_model.delete_org_model(session.org_id)
    return None


#: Model IDs one may type for a provider that publishes no list.
MAX_TYPED_MODELS = 25


def _key_for(payload: dict, saved: org_model.OrgModel | None) -> tuple[org_model.Preset, str]:
    """The provider and key from the form, or the saved key when it was left
    blank to refresh the models (same provider only)."""
    preset_id = bounded(payload.get("preset") or "", field="preset", limit=40)
    api_key = bounded(payload.get("api_key") or "", field="api_key", limit=MAX_KEY_CHARS,
                      required=False).strip()
    try:
        preset = org_model.get_preset(preset_id)
    except ProviderError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not api_key:
        if saved is None or saved.preset != preset.id:
            raise HTTPException(status_code=400, detail="Paste the API key.")
        api_key = saved.api_key
    return preset, api_key


def _typed(payload: dict) -> list[str]:
    raw = payload.get("models") or []
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="models must be a list.")
    models = [m for m in dict.fromkeys(
        bounded(str(m), field="model", limit=MAX_MODEL_CHARS).strip() for m in raw) if m]
    if len(models) > MAX_TYPED_MODELS:
        raise HTTPException(status_code=400, detail=f"Type at most {MAX_TYPED_MODELS} model IDs.")
    return models


def checked_models(payload: dict, saved: org_model.OrgModel | None,
                   billing: str) -> tuple[org_model.Preset, str, list[str]] | str:
    """``(preset, key, models)``: every chat model on the key's own list, from one
    request that also proves the key. Nobody picks; the chat menu offers them all.
    Shared by the company's key and a person's own.

    A provider with no list returns its message (type the IDs) until IDs are
    typed; each typed ID then gets one short test call, in parallel."""
    preset, api_key = _key_for(payload, saved)
    try:
        models = org_model.list_provider_models(preset, api_key)
    except org_model.ModelListUnavailable as exc:
        typed = _typed(payload)
        if not typed:
            return str(exc)
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=min(8, len(typed))) as pool:
            list(pool.map(lambda m: _probe(preset, m, api_key, billing), typed))
        return preset, api_key, typed
    except ProviderError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not models:
        raise HTTPException(status_code=400, detail=f"{preset.label} lists no chat models for this key.")
    return preset, api_key, models


#: The admin's limits on the company's key, in tokens (input and output together); 0 = no limit.
LIMIT_FIELDS = ("person_tokens_per_minute", "person_tokens_per_day",
                "company_tokens_per_minute", "company_tokens_per_day")
#: Far above any real use, so a typo cannot overflow the column.
MAX_LIMIT_TOKENS = 1_000_000_000


def token_limit(payload: dict, name: str) -> int:
    """A whole number of tokens from 0 (no limit) to ``MAX_LIMIT_TOKENS``."""
    raw = payload.get(name, 0)
    if isinstance(raw, bool) or not isinstance(raw, int) or not 0 <= raw <= MAX_LIMIT_TOKENS:
        raise HTTPException(status_code=400,
                            detail=f"{name} must be a whole number from 0 to {MAX_LIMIT_TOKENS:,}")
    return raw


@router.get("/limits")
def get_limits(session: SessionClaims = Depends(require_admin)):
    """The limits on the company's own key. Zeros when the admin has set none."""
    from ..security.ai_spend import org_limits

    return {"limits": dict(zip(LIMIT_FIELDS, org_limits(session.org_id)))}


@router.put("/limits")
def put_limits(payload: dict, session: SessionClaims = Depends(require_admin)):
    """Save the limits on the company's own key. Handbook's model keeps its own."""
    from ..db.connection import get_connection
    from ..security.ai_spend import forget_org_limits, org_limits

    values = [token_limit(payload, name) for name in LIMIT_FIELDS]
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO org_ai_limits (org_id, person_tokens_per_minute, person_tokens_per_day, "
            "company_tokens_per_minute, company_tokens_per_day, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, now()) ON CONFLICT (org_id) DO UPDATE SET "
            "person_tokens_per_minute = EXCLUDED.person_tokens_per_minute, "
            "person_tokens_per_day = EXCLUDED.person_tokens_per_day, "
            "company_tokens_per_minute = EXCLUDED.company_tokens_per_minute, "
            "company_tokens_per_day = EXCLUDED.company_tokens_per_day, updated_at = now()",
            (session.org_id, *values),
        )
    forget_org_limits(session.org_id)
    return {"limits": dict(zip(LIMIT_FIELDS, org_limits(session.org_id)))}
