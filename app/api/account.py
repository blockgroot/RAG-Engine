"""A member's own settings: "Linked accounts".

Scoped to ``(org_id, user_id)`` from the session. A link changes who the
graph credits, never what anyone may read.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from ..auth import build_oauth_provider
from ..auth.github_oauth import GitHubAppProvider
from ..auth import email_change
from ..auth.email import send_email_change_verification_safe
from ..auth.oauth_state import LINK_GITHUB, consume_link_state, create_state
from ..auth.users import assert_company_email, get_user
from ..config.settings import ApiSettings, EmailSettings
from ..core.exceptions import AuthError, ConfigurationError, OAuthError
from ..security.rate_limit import limit_email
from .validation import MAX_EMAIL_CHARS, bounded
from ..graph import identities
from .deps import SessionClaims, get_session, public_api_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/account", tags=["account"])

_ACCOUNT_PATH = "/account"


def _serialize(identity: identities.Identity) -> dict:
    return {
        "id": identity.id,
        "provider": identity.provider,
        "account": identity.external_id,
        "email": identity.email,
        "display_name": identity.display_name,
        "verified_by": identity.verified_by,
        # Only an OAuth link is the member's to remove; an email link would
        # simply come back on the next sync (see identities.unlink).
        "can_unlink": identity.verified_by == identities.VERIFIED_BY_OAUTH,
    }


def _on_identity_change(org_id: str) -> None:
    """Re-attribute graph edges after a link or unlink. Never fails the request."""
    try:
        from ..graph.builder import rebuild_people

        rebuild_people(org_id)
    except Exception:  # noqa: BLE001 - a stale graph is not a failed link
        logger.warning("account: graph rebuild after identity change failed", exc_info=True)


@router.get("/identities")
def list_identities(session=Depends(get_session)):
    try:
        # Cheap and org-scoped: a member who signed up after their Slack
        # identity was first seen is linked the moment they look.
        identities.auto_link_by_email(session.org_id)
    except Exception:  # noqa: BLE001 - listing must not depend on it
        logger.warning("account: auto-link on list failed", exc_info=True)
    linked = identities.list_for_user(session.org_id, session.user_id)
    github_available = True
    try:
        build_oauth_provider("github")
    except (OAuthError, ConfigurationError):
        github_available = False
    return {
        "identities": [_serialize(i) for i in linked],
        "github_link_available": github_available,
    }


@router.get("/identities/github/link")
def start_github_link(session=Depends(get_session)):
    """Send the member to GitHub to prove which account is theirs."""
    try:
        provider = build_oauth_provider("github")
    except (OAuthError, ConfigurationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state = create_state(session.org_id, LINK_GITHUB, user_id=session.user_id)
    return RedirectResponse(url=provider.authorize_url(state))


@router.delete("/identities/{identity_id}")
def remove_identity(identity_id: str, session=Depends(get_session)):
    if not identities.unlink(session.org_id, session.user_id, identity_id):
        raise HTTPException(status_code=404, detail="No linked account to remove")
    _on_identity_change(session.org_id)
    return {"ok": True}


def finish_github_link(provider, code: str, state: str, settings: ApiSettings) -> RedirectResponse:
    """Complete "Link your GitHub account" from the shared GitHub callback.

    The org and person come from the consumed state, so a forwarded callback
    links only whoever clicked. Failures land on the settings page with a reason.
    """
    base = (settings.frontend_url or "").rstrip("/")

    def back(query: str) -> RedirectResponse:
        return RedirectResponse(url=f"{base}{_ACCOUNT_PATH}?{query}")

    try:
        org_id, user_id = consume_link_state(state, provider=LINK_GITHUB)
        if not isinstance(provider, GitHubAppProvider):
            raise OAuthError("GitHub is not configured for account linking")
        login, name = provider.identify_user(code)
        identities.link_github(org_id, user_id, login, name)
    except OAuthError as exc:
        logger.info("account: GitHub link failed: %s", exc)
        return back("link_error=github")
    _on_identity_change(org_id)
    return back("linked=github")


# -- Personal memory ------------------------------------------------------------
# Scoped to (org_id, user_id): nobody else sees, pins or deletes a fact, not
# even an admin, whose only control is the company switch.


def _fact(f) -> dict:
    return {
        "id": f.id,
        "kind": f.kind,
        "text": f.text,
        "pinned": f.pinned,
        "created_at": f.created_at.isoformat() if f.created_at else None,
    }


@router.get("/memory")
def get_memory(session=Depends(get_session)):
    from ..config.settings import PersonalMemorySettings
    from ..memory import personal

    available = PersonalMemorySettings.from_env().enabled
    org_on, user_on = personal.switches(session.org_id, session.user_id)
    return {
        # Off for the deployment: the page says so instead of an empty list.
        "available": available,
        "org_enabled": org_on,
        "enabled": user_on,
        "can_manage_org": session.role == "admin",
        "facts": [_fact(f) for f in personal.list_facts(session.org_id, session.user_id)],
    }


@router.put("/name")
def set_name(body: dict, session=Depends(get_session)):
    from ..auth.users import set_display_name

    name = body.get("name")
    if not isinstance(name, str):
        raise HTTPException(status_code=400, detail="name must be text")
    try:
        return {"name": set_display_name(session.user_id, session.org_id, name)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/memory/settings")
def set_memory_enabled(body: dict, session=Depends(get_session)):
    from ..memory import personal

    enabled = body.get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(status_code=400, detail="enabled must be true or false")
    personal.set_user_enabled(session.org_id, session.user_id, enabled)
    return {"enabled": enabled}


@router.put("/memory/org")
def set_org_memory_enabled(body: dict, session=Depends(get_session)):
    from ..memory import personal

    if session.role != "admin":
        raise HTTPException(status_code=403, detail="Admin role required")
    enabled = body.get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(status_code=400, detail="enabled must be true or false")
    personal.set_org_enabled(session.org_id, enabled)
    return {"org_enabled": enabled}


@router.post("/memory/{fact_id}/pin")
def pin_memory(fact_id: str, body: dict, session=Depends(get_session)):
    from ..memory import personal

    pinned = body.get("pinned")
    if not isinstance(pinned, bool):
        raise HTTPException(status_code=400, detail="pinned must be true or false")
    if not _is_uuid(fact_id) or not personal.set_pinned(session.org_id, session.user_id, fact_id, pinned):
        raise HTTPException(status_code=404, detail="No such memory")
    return {"id": fact_id, "pinned": pinned}


@router.delete("/memory/{fact_id}")
def delete_memory(fact_id: str, session=Depends(get_session)):
    from ..memory import personal

    if not _is_uuid(fact_id) or not personal.delete_fact(session.org_id, session.user_id, fact_id):
        raise HTTPException(status_code=404, detail="No such memory")
    return {"deleted": fact_id}


@router.delete("/memory")
def clear_memory(session=Depends(get_session)):
    from ..memory import personal

    return {"deleted": personal.clear_facts(session.org_id, session.user_id)}



# -- sign-in email ------------------------------------------------------------
# A change keeps the old address as an alias (`auth/email_change.py`).


@router.get("/emails")
def list_emails(session=Depends(get_session)):
    user = get_user(session.user_id)
    return {
        "email": user.email if user else None,
        "prior": email_change.prior_emails(session.user_id),
    }


@router.post("/email")
def request_email_change(
    body: dict,
    request: Request,
    background_tasks: BackgroundTasks,
    session=Depends(get_session),
):
    """Mail a confirmation link to the NEW address; nothing changes until it is used.

    The session proves the account, the link proves the address.
    """
    email = bounded(
        (body.get("email") or "").strip().lower(), field="Email", limit=MAX_EMAIL_CHARS
    )
    limit_email(f"user:{session.user_id}")
    try:
        assert_company_email(email, session.org_id)
        token = email_change.request_email_change(session.user_id, email)
    except AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    link = f"{public_api_url(request)}/auth/email-change/confirm?token={token}"
    background_tasks.add_task(send_email_change_verification_safe, email, link)
    return {
        "status": "sent",
        "message": f"We sent a confirmation link to {email}. Your email changes when you use it.",
        # Same console-mode echo as the magic link: with no real mail going out
        # there is no inbox to find the link in.
        "dev_link": link if EmailSettings.from_env().sender == "console" else None,
    }


@router.delete("/emails/{email}")
def remove_prior_email(email: str, session=Depends(get_session)):
    """Forget a prior address. Documents shared ONLY with it stop matching."""
    if not email_change.remove_prior_email(session.user_id, email):
        raise HTTPException(status_code=404, detail="No such prior email.")
    return {"removed": email.strip().lower()}


def _is_uuid(value: str) -> bool:
    import uuid as _uuid

    try:
        _uuid.UUID(value)
        return True
    except (ValueError, TypeError):
        return False


# --- Your own model ------------------------------------------------------------
# A person's own key and model: only they can pick it, they pay for it, and
# Handbook's and the admin's limits never apply to it, only limits they set
# themselves (0 = none, the default). The key is write-only.


def _own_keys_session(session: SessionClaims = Depends(get_session)) -> SessionClaims:
    """404 while own keys are switched off (``OWN_KEYS_ENABLED``). Deleting a
    saved key stays allowed."""
    from ..llm.own_model import own_keys_on

    if not own_keys_on():
        raise HTTPException(status_code=404, detail="Not Found")
    return session


@router.get("/llm-model")
def get_own_model(session: SessionClaims = Depends(_own_keys_session)):
    """The person's own model (never the key), and the providers they may use."""
    from ..llm import org_model, own_model

    return {
        "model": own_model.get_own_model_summary(session.org_id, session.user_id),
        "presets": [{"id": p.id, "label": p.label, "models_url": p.models_url}
                    for p in org_model.PRESETS],
    }


@router.put("/llm-model")
def put_own_model(payload: dict, session: SessionClaims = Depends(_own_keys_session)):
    """Save your key with every chat model it lists. Saving turns "use my own
    key everywhere" on. A provider with no list answers ``type_ids`` first."""
    from ..llm import own_model
    from .llm_model import checked_models, token_limit

    per_minute = token_limit(payload, "tokens_per_minute")
    per_day = token_limit(payload, "tokens_per_day")
    checked = checked_models(
        payload, own_model.get_own_model(session.org_id, session.user_id), own_model.OWN)
    if isinstance(checked, str):
        return {"model": None, "type_ids": checked}
    preset, api_key, models = checked
    own_model.save_own_model(session.org_id, session.user_id, preset.id, models, api_key,
                             per_minute, per_day)
    return {"model": own_model.get_own_model_summary(session.org_id, session.user_id)}


@router.put("/llm-model/use")
def put_own_model_use(payload: dict, session: SessionClaims = Depends(_own_keys_session)):
    """"Use my own key everywhere": on, chat, Slack and your reports run on your
    key; off, your company's key does."""
    from ..llm import own_model

    on = payload.get("use_everywhere")
    if not isinstance(on, bool):
        raise HTTPException(status_code=400, detail="use_everywhere must be true or false")
    if not own_model.set_use_everywhere(session.org_id, session.user_id, on):
        raise HTTPException(status_code=404, detail="Add your own model first.")
    return {"model": own_model.get_own_model_summary(session.org_id, session.user_id)}


@router.put("/llm-model/limits")
def put_own_limits(payload: dict, session: SessionClaims = Depends(_own_keys_session)):
    """Change the limits on your own key without entering the key again."""
    from ..llm import own_model
    from .llm_model import token_limit

    per_minute = token_limit(payload, "tokens_per_minute")
    per_day = token_limit(payload, "tokens_per_day")
    if not own_model.save_own_limits(session.org_id, session.user_id, per_minute, per_day):
        raise HTTPException(status_code=404, detail="Add your own model first.")
    return {"model": own_model.get_own_model_summary(session.org_id, session.user_id)}


@router.delete("/llm-model", status_code=204)
def delete_own_model(session: SessionClaims = Depends(get_session)):
    from ..llm import own_model

    own_model.delete_own_model(session.org_id, session.user_id)
    return None
