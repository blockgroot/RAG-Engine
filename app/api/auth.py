"""Auth routes for signup approval, magic-link login, and source connects."""

from __future__ import annotations

from urllib.parse import quote

import html
import logging
import re

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from ..auth import email_change
from ..auth.email import send_email_changed_notice_safe
from ..auth import (
    GitHubAppProvider,
    build_oauth_provider,
    consume_approve_token,
    consume_magic_link_token,
    consume_reject_token,
    consume_state,
    create_magic_link_token,
    create_session_token,
    create_state,
    create_signup_request,
    peek_state_workspace,
    get_pending_request_for_email,
    get_request_by_approve_token,
    get_request_by_reject_token,
    get_user_by_email,
    save_connection,
    set_connection_config,
    send_magic_link_email_safe,
    send_signup_approved_email_safe,
    send_signup_rejected_email_safe,
    send_signup_request_notification_email_safe,
)
from ..config.settings import ApiSettings, AuthSettings, EmailSettings
from ..core.exceptions import AuthError, ConfigurationError, OAuthError, SourceError
from ..githublive import refresh_installation_scope
from ..jobs.autosync import sync_after_connect
from ..security.client_ip import resolve_client_ip
from ..security.rate_limit import limit_email
from ..vectorstore import build_vector_store
from ..askfriend import slack_link
from ..organise import remove as organise_remove
from ..auth.oauth_state import LINK_GITHUB, peek_state_provider
from ..workspaces import assert_member
from .deps import SESSION_COOKIE_FLAGS, SESSION_COOKIE_NAME, get_session, public_api_url
from .validation import MAX_EMAIL_CHARS, MAX_NAME_CHARS, bounded

router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger(__name__)


def _dev_link(link: str) -> str | None:
    """The magic link, returned only in ``console`` email mode (no inbox to check); otherwise ``None``."""
    return link if EmailSettings.from_env().sender == "console" else None


def _build_magic_link(email: str) -> str:
    token = create_magic_link_token(email)
    base = (ApiSettings.from_env().frontend_url or "").rstrip("/")
    return f"{base}/verify?token={token}"


#: A self-hosted copy (SIGNUP_ENABLED=false) has one company, created at
#: install; everyone else joins by an admin's invite.
_SIGNUP_OFF = "This Handbook doesn't take new sign-ups. Ask your Handbook admin to invite you."
_NO_ACCOUNT_INVITE_ONLY = (
    "We couldn't find an account for that email. Ask your Handbook admin to invite you."
)


@router.post("/signup")
def signup(body: dict, background_tasks: BackgroundTasks, http_request: Request):
    """Queue a request to create a new org; nothing is created here.

    The platform owner approves it from the email; only then are the org and
    admin created. An existing user or pending request is refused.
    """
    if not AuthSettings.from_env().signup_enabled:
        raise HTTPException(status_code=403, detail=_SIGNUP_OFF)
    email = bounded(
        (body.get("email") or "").strip().lower(),
        field="Email",
        limit=MAX_EMAIL_CHARS,
    )
    if "@" not in email:
        raise HTTPException(status_code=400, detail="A valid email is required")
    company_name = bounded(
        (body.get("company_name") or "").strip(),
        field="Company name",
        limit=MAX_NAME_CHARS,
    )
    if get_user_by_email(email) is not None:
        raise HTTPException(status_code=400, detail="An account already exists for this email")
    if get_pending_request_for_email(email) is not None:
        raise HTTPException(
            status_code=400, detail="A request for this email is already pending review"
        )

    try:
        request = create_signup_request(email, company_name)
    except AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    owner_email = EmailSettings.from_env().owner_notification_email
    if owner_email:
        base = public_api_url(http_request)
        approve_link = f"{base}/auth/signup-requests/approve?token={request.approve_token}"
        reject_link = f"{base}/auth/signup-requests/reject?token={request.reject_token}"
        background_tasks.add_task(
            send_signup_request_notification_email_safe,
            owner_email,
            email,
            company_name,
            approve_link,
            reject_link,
        )

    return {
        "message": (
            "Thanks — your request to create an organization has been received "
            "and is pending review."
        )
    }


@router.post("/magic-link")
def request_magic_link(
    body: dict,
    background_tasks: BackgroundTasks,
    request: Request,
    settings: ApiSettings = Depends(ApiSettings.from_env),
):
    email = (body.get("email") or "").strip().lower()
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="A valid email is required")

    # This endpoint intentionally reveals whether an account exists, so rate-limit
    # it by client IP rather than the shared proxy address.
    limit_email(f"ip:{resolve_client_ip(request)}")

    user = get_user_by_email(email)
    dev_link = None
    known = user is not None and user.org_id is not None
    if known:
        token = create_magic_link_token(email)
        base = (settings.frontend_url or "").rstrip("/")
        link = f"{base}/verify?token={token}"
        background_tasks.add_task(send_magic_link_email_safe, email, link)
        dev_link = _dev_link(link)

    if known:
        return {
            "status": "sent",
            "message": "A sign-in link is on its way. It expires shortly and works once.",
            "dev_link": dev_link,
        }

    signup_enabled = AuthSettings.from_env().signup_enabled
    return {
        "status": "no_account",
        "message": (
            "We couldn't find an account for that email. If your company already "
            "uses Handbook, ask an admin to invite you. If not, you can set your "
            "company up."
            if signup_enabled
            else _NO_ACCOUNT_INVITE_ONLY
        ),
        "signup_enabled": signup_enabled,
        "dev_link": None,
    }


@router.get("/magic-link/verify")
def verify_magic_link(token: str, settings: ApiSettings = Depends(ApiSettings.from_env)):
    try:
        email = consume_magic_link_token(token)
    except AuthError:
        return HTMLResponse(_expired_link_page(settings), status_code=401)

    user = get_user_by_email(email)
    if user is None or user.org_id is None:
        raise HTTPException(status_code=401, detail="No resolved organization for this account")

    try:
        session_token = create_session_token(user)
    except (AuthError, ConfigurationError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    base = (settings.frontend_url or "").rstrip("/")
    response = RedirectResponse(url=f"{base}/" if base else "/")
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session_token,
        max_age=AuthSettings.from_env().session_ttl_minutes * 60,
        **SESSION_COOKIE_FLAGS,
    )
    return response


@router.post("/logout")
def logout():
    """Clear the session cookie. Idempotent — safe even when already signed out."""
    response = JSONResponse({"status": "signed_out"})
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        **SESSION_COOKIE_FLAGS,
    )
    return response


@router.get("/{provider}/authorize")
def authorize(
    provider: str,
    workspace_id: str | None = None,
    session=Depends(get_session),
    settings: ApiSettings = Depends(ApiSettings.from_env),
):
    """Start a connect flow.

    Without ``workspace_id``: org-wide, admin only. With it: the space owner
    connects a source into their space (an ordinary member cannot repoint it).
    """
    if workspace_id is None:
        if session.role != "admin":
            raise HTTPException(status_code=403, detail="Admin role required")
    else:
        try:
            role = assert_member(workspace_id, session.org_id, session.user_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if role != "owner":
            raise HTTPException(
                status_code=403, detail="Only the workspace owner can connect a source"
            )

    state = create_state(session.org_id, provider, workspace_id=workspace_id)
    try:
        url = build_oauth_provider(provider, org_id=session.org_id).authorize_url(state)
    except ConfigurationError:
        # This is a browser navigation, not a fetch: a JSON 400 rendered as a
        # blank page. The guide page says what to set up, and by whom.
        space = f"&space={quote(workspace_id)}" if workspace_id else ""
        return _frontend_redirect(settings, f"/connect/setup?provider={quote(provider)}{space}")
    return RedirectResponse(url=url)


def _frontend_redirect(settings: ApiSettings, path: str) -> RedirectResponse:
    base = (settings.frontend_url or "").rstrip("/")
    return RedirectResponse(url=f"{base}{path}" if base else path)


def _github_conflict_error_code(conflict_workspace_id: str | None) -> str:
    """Map a conflicting surface to a frontend banner code."""
    # Org-wide conflict → the familiar "same as company" copy on spaces.
    if conflict_workspace_id is None:
        return "github_same_install"
    return "github_install_in_use"


def _github_connect_error_path(
    workspace_id: str | None, code: str
) -> str:
    if workspace_id is not None:
        return f"/workspaces/{workspace_id}?connect_error={code}"
    return f"/admin/connections?connect_error={code}"


def _github_connect_success_path(workspace_id: str | None) -> str:
    if workspace_id is not None:
        return f"/workspaces/{workspace_id}?connected=github"
    return "/onboarding?connected=github"


GITHUB_FINISH_CONNECT = "github_finish_connect"


def _github_finish_path(workspace_id: str | None) -> str:
    """Where to land someone whose GitHub redirect could not be completed.

    The page they started from, else ``/workspaces`` (``/admin/connections``
    would loop a non-admin space owner through the admin guard).
    """
    if workspace_id is not None:
        return f"/workspaces/{workspace_id}?connect_error={GITHUB_FINISH_CONNECT}"
    return f"/workspaces?connect_error={GITHUB_FINISH_CONNECT}"


def _workspace_from_optional_state(state: str | None, provider: str) -> str | None:
    """Best-effort workspace id for choosing a redirect. Never authorizes."""
    if not state:
        return None
    return peek_state_workspace(state, provider=provider)


def _persist_github_connection(
    org_id: str,
    workspace_id: str | None,
    tokens,
    installation_id: str,
) -> str | None:
    """Save the GitHub connection or return a connect_error code.

    An ``installation_id`` binds to one surface per org; reconnecting the same surface is allowed.
    """
    from ..auth.github_installations import find_github_installation_conflict

    conflict = find_github_installation_conflict(
        org_id, installation_id, for_workspace_id=workspace_id
    )
    if conflict is not None:
        return _github_conflict_error_code(conflict.workspace_id)

    save_connection(org_id, "github", tokens, workspace_id=workspace_id)
    set_connection_config(
        org_id,
        "github",
        {
            "installation_id": installation_id,
            "account_login": tokens.external_workspace_id,
        },
        workspace_id=workspace_id,
    )
    try:
        refresh_installation_scope(org_id, workspace_id)
    except (OAuthError, ConfigurationError, SourceError):
        pass
    return None


@router.get("/github/installations/pending/{token}")
def github_install_pending_detail(token: str):
    """GitHub App installs the user may bind, with availability flags.

    Holding ``token`` is the capability. Installs used by another surface in
    this org are marked unavailable.
    """
    from ..auth.github_installations import (
        find_github_installation_conflict,
        summarize_installation,
    )
    from ..auth.github_pending import get_github_install_pending

    try:
        pending = get_github_install_pending(token)
        provider = build_oauth_provider("github")
        assert isinstance(provider, GitHubAppProvider)
        raw = provider._list_installations(pending.access_token)
    except (OAuthError, ConfigurationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    choices = []
    for item in raw:
        summary = summarize_installation(item)
        conflict = find_github_installation_conflict(
            pending.org_id,
            summary["id"],
            for_workspace_id=pending.workspace_id,
        )
        available = conflict is None and bool(summary["login"])
        reason = None
        if conflict is not None:
            reason = (
                "Already linked under Company → Sources"
                if conflict.workspace_id is None
                else "Already linked to another space in this company"
            )
        choices.append({**summary, "available": available, "unavailable_reason": reason})

    fresh_state = create_state(
        pending.org_id, "github", workspace_id=pending.workspace_id
    )
    install_another_url = provider.install_url(fresh_state)
    from urllib.parse import urlparse, urlencode

    install_path = urlparse(install_another_url).path
    install_query = urlparse(install_another_url).query
    return_to = install_path + (f"?{install_query}" if install_query else "")
    switch_account_url = (
        "https://github.com/logout?" + urlencode({"return_to": return_to})
    )

    return {
        "scope": "workspace" if pending.workspace_id else "org",
        "workspace_id": pending.workspace_id,
        "installations": choices,
        "hint": (
            "Pick the GitHub account this *space* should use. It must be different "
            "from Company → Sources."
            if pending.workspace_id
            else "Pick the GitHub account for *Company → Sources* (usually your "
            "company Organization). Spaces will need a different account."
        ),
        "install_another_url": install_another_url,
        "switch_account_url": switch_account_url,
    }


@router.post("/github/installations/pending/{token}")
def github_install_pending_choose(
    token: str,
    body: dict,
    settings: ApiSettings = Depends(ApiSettings.from_env),
):
    """Complete connect after the user picks an installation on the choose page."""
    from ..auth.github_pending import consume_github_install_pending

    installation_id = str((body or {}).get("installation_id") or "").strip()
    if not installation_id:
        raise HTTPException(status_code=400, detail="installation_id is required")

    try:
        pending = consume_github_install_pending(token)
        provider = build_oauth_provider("github")
        assert isinstance(provider, GitHubAppProvider)
        tokens, verified_id = provider.tokens_for_installation(
            pending.access_token,
            installation_id,
            refresh_token=pending.refresh_token,
            expires_at=pending.token_expires_at,
        )
        error = _persist_github_connection(
            pending.org_id, pending.workspace_id, tokens, verified_id
        )
    except (OAuthError, ConfigurationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if error:
        path = _github_connect_error_path(pending.workspace_id, error)
    else:
        path = _github_connect_success_path(pending.workspace_id)
    base = (settings.frontend_url or "").rstrip("/")
    return {"redirect_to": f"{base}{path}" if base else path}


@router.get("/{provider}/callback")
def callback(
    provider: str,
    code: str | None = None,
    state: str | None = None,
    installation_id: str | None = None,
    setup_action: str | None = None,
    settings: ApiSettings = Depends(ApiSettings.from_env),
):
    """Finish a connect flow, including GitHub's install-redirect variant."""
    from ..auth.github_pending import create_github_install_pending

    # Google and Slack sign in through the company's own app, and which
    # company this is comes from the state, so those are built after it.
    is_github = provider.lower() == "github"
    oauth_provider = None
    if is_github:
        try:
            oauth_provider = build_oauth_provider(provider)
        except (OAuthError, ConfigurationError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not code:
        if not is_github:
            raise HTTPException(
                status_code=400,
                detail=(
                    "This connect link is incomplete (no authorization code). "
                    "Start the connection again from Sources."
                ),
            )
        return _frontend_redirect(
            settings,
            _github_finish_path(_workspace_from_optional_state(state, provider)),
        )

    if not state:
        if not is_github:
            raise HTTPException(
                status_code=400,
                detail=(
                    "This connect link is incomplete (no state). Start the "
                    "connection again from Sources."
                ),
            )
        return _frontend_redirect(settings, _github_finish_path(None))

    if is_github and peek_state_provider(state) == LINK_GITHUB:
        # "Link your GitHub account" shares this callback (one URL per App). Routed
        # and consumed by the state's provider, so neither flow completes the other.
        from .account import finish_github_link

        return finish_github_link(oauth_provider, code, state, settings)

    if provider.lower() == "slack" and peek_state_provider(state) == slack_link.PROVIDER:
        # Ask a friend's personal Slack sign-in shares this callback the same way.
        try:
            slack_link.finish(code, state)
        except (OAuthError, ConfigurationError) as exc:
            logger.info("ask-friend: Slack sign-in failed: %s", exc)
            return _frontend_redirect(settings, "/account?link_error=slack")
        return _frontend_redirect(settings, "/account?linked=slack")

    cleanup = {organise_remove.GOOGLE: ("google", organise_remove.finish),
               organise_remove.NOTION: ("notion", organise_remove.finish_notion)}.get(peek_state_provider(state))
    if cleanup and provider.lower() == cleanup[0]:
        # Cleanup's own sign-in (move to Trash as the reviewer), routed the same way.
        tool, finish = cleanup
        workspace_id = peek_state_workspace(state, provider=organise_remove.SIGN_IN[tool])
        page = f"/workspaces/{workspace_id}/organise" if workspace_id else "/admin/organise"
        try:
            finish(code, state)
        except (OAuthError, ConfigurationError) as exc:
            logger.info("organise: %s sign-in failed: %s", tool, exc)
            return _frontend_redirect(settings, f"{page}?link_error={tool}")
        return _frontend_redirect(settings, f"{page}?linked={tool}")

    try:
        org_id, workspace_id = consume_state(state, provider=provider)

        if is_github:
            if installation_id:
                tokens, verified_installation_id = (
                    oauth_provider.exchange_code_with_installation(
                        code, installation_id
                    )
                )
                error = _persist_github_connection(
                    org_id, workspace_id, tokens, verified_installation_id
                )
                if error:
                    return _frontend_redirect(
                        settings, _github_connect_error_path(workspace_id, error)
                    )
            else:
                access, refresh, expires_at, installations = (
                    oauth_provider.exchange_code_list_installations(code)
                )
                if not installations:
                    fresh = create_state(org_id, provider, workspace_id=workspace_id)
                    return RedirectResponse(url=oauth_provider.install_url(fresh))
                pending = create_github_install_pending(
                    org_id,
                    workspace_id=workspace_id,
                    access_token=access,
                    refresh_token=refresh,
                    token_expires_at=expires_at,
                )
                return _frontend_redirect(
                    settings, f"/connect/github/choose?pending={pending}"
                )
        else:
            oauth_provider = build_oauth_provider(provider, org_id=org_id)
            tokens = oauth_provider.exchange_code(code)
            connection_id = save_connection(
                org_id, provider, tokens, workspace_id=workspace_id
            )
            # Connecting is the request to index, so sync now. `sync_after_connect` skips
            # only a first connect that still needs its scope picked; a reconnect keeps
            # its scope and syncs.
            sync_after_connect(
                org_id, connection_id, provider=provider,
                workspace_id=workspace_id,
            )
    except (OAuthError, ConfigurationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return _frontend_redirect(
        settings,
        (
            f"/workspaces/{workspace_id}?connected={provider}"
            if workspace_id is not None
            else f"/onboarding?connected={provider}"
        ),
    )


_PAGE_STYLE = """
:root {
  --font-ui: "Avenir Next", "Segoe UI", system-ui, sans-serif;
  --bg: #f5faf8; --surface: #ffffff; --tint: #eef3f2;
  --ink: #0c111d; --ink-muted: #5d6675;
  --line: #dce8e3;
  --accent: #0f766e; --accent-strong: #0d5c56; --accent-ink: #f0fdfa;
  --ok: #1a7a52; --warn: #9a5b18;
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; color: var(--ink); font-family: var(--font-ui); }
body {
  min-height: 100vh; display: grid; place-items: center; padding: 2.5rem 1rem;
  background: radial-gradient(60rem 28rem at 85% -6rem, #e3f0ec, transparent 70%), var(--bg);
}
.panel { width: min(100%, 27rem); animation: rise-in 0.4s cubic-bezier(0.22, 1, 0.36, 1) both; }
@keyframes rise-in { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
@media (prefers-reduced-motion: reduce) { .panel { animation: none; } }
.brand { display: flex; align-items: center; justify-content: center; gap: 0.55rem; margin-bottom: 1.4rem;
  font-weight: 700; font-size: 1.1rem; letter-spacing: -0.01em; }
.brand-mark {
  position: relative; width: 2.2rem; height: 2.2rem; display: inline-grid; place-items: center;
  overflow: hidden; border-radius: 0.72rem;
  background: linear-gradient(145deg, #10201e 0%, #0f766e 100%);
  box-shadow: 0 9px 20px -13px rgba(15, 118, 110, 0.75), inset 0 0 0 1px rgba(216, 243, 107, 0.22);
}
.brand-mark::before { content: ""; position: absolute; width: 1.7rem; height: 1.7rem; top: -0.75rem; right: -0.6rem;
  border: 1px solid rgba(216, 243, 107, 0.35); border-radius: 50%; }
.brand-mark::after { content: ""; position: absolute; right: 0.32rem; bottom: 0.3rem; width: 0.25rem; height: 0.25rem;
  border-radius: 50%; background: #ff8c75; }
.brand-mark b { position: relative; font-weight: 800; font-size: 1.05rem; letter-spacing: -0.1em; line-height: 1; transform: translateX(-0.04em); }
.brand-mark b span:first-child { color: #f4fff8; }
.brand-mark b span:last-child { color: #d8f36b; margin-left: -0.04em; }
.sheet {
  background: var(--surface); border: 1px solid var(--line); border-radius: 20px; overflow: hidden;
  box-shadow: 0 30px 60px -36px rgba(12, 17, 29, 0.35), 0 2px 6px rgba(12, 17, 29, 0.04);
}
.sheet-head { padding: 1.5rem 1.75rem 1.3rem; background: var(--tint); border-bottom: 1px solid var(--line); }
.sheet-body { padding: 1.4rem 1.75rem 1.6rem; }
.sheet-body > * + * { margin-top: 1rem; }
.kicker {
  display: inline-block; margin: 0 0 0.65rem; padding: 0.22rem 0.7rem; border-radius: 999px;
  background: var(--surface); border: 1px solid var(--line); color: var(--accent-strong);
  font-size: 0.78rem; font-weight: 600;
}
h1 { font-size: 1.5rem; font-weight: 700; letter-spacing: -0.025em; margin: 0; line-height: 1.2; }
.lead { color: var(--ink-muted); font-size: 0.92rem; line-height: 1.55; margin: 0.45rem 0 0; }
.title { display: flex; align-items: center; gap: 0.75rem; }
.status { flex: none; display: inline-grid; place-items: center; width: 2.1rem; height: 2.1rem; border-radius: 50%;
  color: #fff; }
.status svg { width: 1.1rem; height: 1.1rem; }
.status-ok { background: var(--ok); box-shadow: 0 0 0 5px rgba(26, 122, 82, 0.12); }
.status-warn { background: var(--warn); box-shadow: 0 0 0 5px rgba(154, 91, 24, 0.12); }
.message { margin: 0; font-size: 0.95rem; line-height: 1.55; overflow-wrap: anywhere; }
.rows { margin: 0; }
.row { display: flex; justify-content: space-between; gap: 1rem; font-size: 0.92rem; padding: 0.65rem 0; }
.row + .row { border-top: 1px solid var(--line); }
.row dt { color: var(--ink-muted); }
.row dd { margin: 0; font-weight: 650; text-align: right; overflow-wrap: anywhere; }
form > * + * { margin-top: 1rem; }
.field { display: flex; flex-direction: column; gap: 0.4rem; }
.field label { font-size: 0.85rem; font-weight: 600; }
.input {
  font: inherit; font-size: 0.95rem; height: 2.8rem; padding: 0 0.9rem; border: 1px solid var(--line);
  border-radius: 12px; background: var(--bg); color: var(--ink); width: 100%;
}
.input:focus { outline: none; background: #fff; border-color: var(--accent); box-shadow: 0 0 0 4px rgba(15, 118, 110, 0.14); }
.button {
  font: inherit; font-size: 0.95rem; font-weight: 650; height: 2.85rem; padding: 0 1.2rem;
  border-radius: 999px; border: 0; cursor: pointer; text-decoration: none;
  display: inline-flex; align-items: center; justify-content: center; width: 100%;
  background: var(--accent-strong); color: var(--accent-ink);
  transition: background 0.15s, transform 0.15s;
}
.button:hover { background: #0a4a45; transform: translateY(-1px); }
.button:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
.button-danger { background: #9a4620; }
.button-danger:hover { background: #7f3818; }
.banner { padding: 0.8rem 1rem; border-radius: 12px; font-size: 0.92rem;
  background: rgba(26, 122, 82, 0.08); border: 1px solid rgba(26, 122, 82, 0.25); }
code { font-size: 0.88em; background: var(--tint); padding: 0.1em 0.35em; border-radius: 5px; }
.foot { margin: 1.1rem 0 0; text-align: center; color: var(--ink-muted); font-size: 0.8rem; }
"""

_STATUS_ICONS = {
    "ok": '<path d="M5 12.5 10 17l9-10" />',
    "warn": '<path d="M12 7v6" /><path d="M12 17h.01" />',
}


def _page(
    title: str,
    *,
    kicker: str,
    heading: str,
    content: str,
    lead: str = "",
    status: str | None = None,
) -> str:
    """One card in the app's sign-in look. These pages are served by the API from
    links in emails, so they carry their own styles and draw the HB mark in HTML
    (the frontend's assets may live on another origin or not be set)."""
    icon = (
        f'<span class="status status-{status}" aria-hidden="true"><svg viewBox="0 0 24 24" '
        f'fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" '
        f'stroke-linejoin="round">{_STATUS_ICONS[status]}</svg></span>'
        if status
        else ""
    )
    lead_html = f'<p class="lead">{lead}</p>' if lead else ""
    return f"""
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} · Handbook</title>
  <style>{_PAGE_STYLE}</style>
</head>
<body>
  <main class="panel">
    <div class="brand">
      <span class="brand-mark" aria-hidden="true"><b><span>H</span><span>B</span></b></span>
      <span>Handbook</span>
    </div>
    <section class="sheet">
      <div class="sheet-head">
        <span class="kicker">{html.escape(kicker)}</span>
        <div class="title">{icon}<h1>{html.escape(heading)}</h1></div>
        {lead_html}
      </div>
      <div class="sheet-body">
        {content}
      </div>
    </section>
  </main>
</body>
</html>
""".strip()


def _rows(*pairs: tuple[str, str]) -> str:
    items = "".join(
        f'<div class="row"><dt>{html.escape(k)}</dt><dd>{html.escape(v)}</dd></div>'
        for k, v in pairs
    )
    return f'<dl class="rows">{items}</dl>'


def _confirm_page(action: str, email: str, company_name: str, token: str) -> str:
    """Render the approve/reject confirmation page."""
    verb = "Approve" if action == "approve" else "Reject"
    button_class = "button" if action == "approve" else "button button-danger"
    extra_field = (
        """<div class="field">
      <label for="reason">Reason (optional, shown to the requester)</label>
      <input class="input" id="reason" name="reason" placeholder="e.g. duplicate of an existing tenant">
    </div>"""
        if action == "reject"
        else ""
    )
    content = f"""
      {_rows(("Company", company_name), ("Email", email))}
      <form method="post">
        <input type="hidden" name="token" value="{html.escape(token)}">
        {extra_field}
        <button class="{button_class}" type="submit">{verb} request</button>
      </form>
    """
    return _page(
        f"{verb} organization request",
        kicker="Organization request",
        heading=f"{verb} this request?",
        lead="Review the details below before you decide.",
        content=content,
    )


def _expired_link_page(settings: ApiSettings) -> str:
    """Shown when a magic-link token is invalid, expired, or already used."""
    base = (settings.frontend_url or "").rstrip("/")
    login_url = f"{base}/login" if base else "/login"
    return _page(
        "Sign-in link expired",
        kicker="Sign-in link",
        heading="This link has expired",
        status="warn",
        lead="Sign-in links work once and expire shortly after they are sent. "
        "Request a new one to sign in.",
        content=f'<a class="button" href="{html.escape(login_url)}">Sign in again</a>',
    )


def _result_page(message: str, *, ok: bool = True, heading: str = "") -> str:
    return _page(
        "Organization request",
        kicker="Organization request",
        heading=heading or ("Done" if ok else "This could not be completed"),
        status="ok" if ok else "warn",
        content=f'<p class="message">{html.escape(message)}</p>',
    )


# -- creating a self-hosted copy's GitHub App (apps/github-app.html) ---------

#: GitHub's one-time manifest code. Checked before it goes into a URL path.
_MANIFEST_CODE = re.compile(r"^[A-Za-z0-9_-]{1,100}$")


def _github_app_page(heading: str, body: str) -> str:
    return _page("GitHub App", kicker="GitHub App", heading=heading, content=body)


@router.get("/github/app-created", response_class=HTMLResponse)
def github_app_created(request: Request, code: str = ""):
    """Finish creating a self-hosted copy's GitHub App from GitHub's one-time code.

    The API cannot write ``.env``, so the four values are shown once, to an
    admin, to paste. Never logged or cached.
    """
    try:
        session = get_session(request)
    except HTTPException:
        return HTMLResponse(_github_app_page(
            "Sign in to Handbook first",
            "<p>Sign in as an admin in this browser, then open this page again "
            "(it is in your browser history). GitHub's link works for an hour.</p>",
        ), status_code=401)
    if session.role != "admin":
        return HTMLResponse(_github_app_page(
            "Admins only", "<p>Only a Handbook admin can finish creating the GitHub App.</p>"
        ), status_code=403)
    if not _MANIFEST_CODE.match(code):
        return HTMLResponse(_github_app_page(
            "No code from GitHub",
            "<p>Open <code>apps/github-app.html</code> and create the App again.</p>",
        ), status_code=400)

    import httpx

    try:
        response = httpx.post(
            f"https://api.github.com/app-manifests/{code}/conversions",
            headers={"Accept": "application/vnd.github+json"},
            timeout=15.0,
        )
        app_data = response.json() if response.status_code in (200, 201) else None
    except (httpx.HTTPError, ValueError):
        app_data = None
    if not app_data or not all(k in app_data for k in ("slug", "client_id", "client_secret", "pem")):
        return HTMLResponse(_github_app_page(
            "GitHub did not accept this link",
            "<p>The link works once, within an hour. If the App was created, open it "
            "in GitHub (Settings → Developer settings → GitHub Apps) and follow "
            "<em>Taking the keys from GitHub instead</em> in docs/CONNECTORS.md. "
            "Otherwise create it again from <code>apps/github-app.html</code>.</p>",
        ), status_code=502)

    lines = "\n".join([
        f"GITHUB_APP_SLUG={app_data['slug']}",
        f"GITHUB_CLIENT_ID={app_data['client_id']}",
        f"GITHUB_CLIENT_SECRET={app_data['client_secret']}",
        # One line in .env, with literal \n where the key's lines break.
        "GITHUB_APP_PRIVATE_KEY=" + str(app_data["pem"]).strip().replace("\n", "\\n"),
    ])
    body = f'''
    <div class="banner banner-ok">GitHub App &ldquo;{html.escape(str(app_data.get("name") or app_data["slug"]))}&rdquo; created.</div>
    <p>1. In <code>.env</code>, replace the four empty <code>GITHUB_…=</code> lines with these.
    They include the App's private key: this page shows them once.</p>
    <textarea id="lines" readonly rows="6" style="width:100%;font-family:monospace;font-size:12px">{html.escape(lines)}</textarea>
    <p><button class="button" type="button"
      onclick="navigator.clipboard.writeText(document.getElementById('lines').value);this.textContent='Copied'">Copy</button></p>
    <p>2. Run <code>docker compose up -d</code>.</p>
    <p>3. In Handbook, open <strong>Sources → GitHub → Connect company account</strong> and
    install the App on the repositories Handbook should read.</p>'''
    return HTMLResponse(
        _github_app_page("Add the App to .env", body),
        headers={"Cache-Control": "no-store"},
    )

# -- sign-in email change (requested from /account, confirmed from the inbox) --


def _email_change_page(message: str, *, ok: bool) -> str:
    return _page(
        "Sign-in email",
        kicker="Sign-in email",
        heading="Done" if ok else "This could not be completed",
        status="ok" if ok else "warn",
        content=f'<p class="message">{html.escape(message)}</p>',
    )


@router.get("/email-change/confirm", response_class=HTMLResponse)
def confirm_email_change_page(token: str):
    """GET renders the confirmation page; only POST changes anything, so a mail
    scanner following the link cannot move someone's account."""
    pending = email_change.peek_email_change(token)
    if pending is None:
        return HTMLResponse(
            _email_change_page("This link is invalid, expired, or already used.", ok=False)
        )
    content = f"""
      {_rows(("From", pending.old_email), ("To", pending.new_email))}
      <form method="post">
        <input type="hidden" name="token" value="{html.escape(token)}">
        <button class="button" type="submit">Change email</button>
      </form>
    """
    return HTMLResponse(_page(
        "Change sign-in email",
        kicker="Sign-in email",
        heading="Change your sign-in email?",
        lead="You will sign in with the new address from now on. Documents "
        "shared with the old one stay readable to you.",
        content=content,
    ))


@router.post("/email-change/confirm", response_class=HTMLResponse)
def do_confirm_email_change(background_tasks: BackgroundTasks, token: str = Form(...)):
    try:
        change = email_change.confirm_email_change(token)
    except AuthError as exc:
        return HTMLResponse(_email_change_page(str(exc), ok=False))
    background_tasks.add_task(send_email_changed_notice_safe, change.old_email, change.new_email)
    background_tasks.add_task(_relink_identities, change.user_id)
    return HTMLResponse(
        _email_change_page(
            f"Your sign-in email is now {change.new_email}. Use it the next time you sign in.",
            ok=True,
        )
    )


def _relink_identities(user_id: str) -> None:
    """Keep the knowledge graph crediting this person under their new address.
    Best-effort: a stale graph is not a failed email change."""
    try:
        from ..auth.users import get_user
        from ..graph import identities
        from ..graph.builder import rebuild_people

        user = get_user(user_id)
        if user and user.org_id:
            identities.auto_link_by_email(user.org_id)
            rebuild_people(user.org_id)
    except Exception:  # noqa: BLE001
        logger.warning("auth: identity relink after email change failed", exc_info=True)


@router.get("/signup-requests/approve", response_class=HTMLResponse)
def confirm_approve_signup_request(token: str):
    """GET renders the confirmation page; only POST mutates state."""
    request = get_request_by_approve_token(token)
    if request is None:
        return HTMLResponse(
            _result_page("This link is invalid, expired, or already used.", ok=False)
        )
    return HTMLResponse(_confirm_page("approve", request.email, request.company_name, token))


@router.post("/signup-requests/approve", response_class=HTMLResponse)
def do_approve_signup_request(token: str = Form(...)):
    store = build_vector_store()
    try:
        request, org_id = consume_approve_token(token, store=store)
    except AuthError as exc:
        return HTMLResponse(_result_page(str(exc), ok=False))

    link = _build_magic_link(request.email)
    send_signup_approved_email_safe(request.email, link)
    return HTMLResponse(
        _result_page(
            f"{request.company_name} ({request.email}) can now sign in.",
            heading="Request approved",
        )
    )


@router.get("/signup-requests/reject", response_class=HTMLResponse)
def confirm_reject_signup_request(token: str):
    request = get_request_by_reject_token(token)
    if request is None:
        return HTMLResponse(
            _result_page("This link is invalid, expired, or already used.", ok=False)
        )
    return HTMLResponse(_confirm_page("reject", request.email, request.company_name, token))


@router.post("/signup-requests/reject", response_class=HTMLResponse)
def do_reject_signup_request(token: str = Form(...), reason: str = Form("")):
    try:
        request = consume_reject_token(token, reason=reason or None)
    except AuthError as exc:
        return HTMLResponse(_result_page(str(exc), ok=False))

    send_signup_rejected_email_safe(request.email, reason or None)
    return HTMLResponse(_result_page(f"The request from {request.email} was rejected.", heading="Request rejected"))
