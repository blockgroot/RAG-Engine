"""The asker's own Slack sign-in, so Ask a friend posts as them, not the bot.

A user token from the company's Slack app ("Sign in with Slack", user scopes only),
kept in ``user_connections`` under ``PROVIDER``. It shares the Slack sign-in callback
(one redirect URL per app) and is told apart by its state's provider, as "Link your
GitHub account" is. The sign-in must be to a Slack workspace this company connected:
company content written into another workspace would leave the company.

``im:history`` lets Slack tell us when the colleague replies in that DM; Slack sends
every DM message of a signed-in person, and ``replies.py`` keeps only the reply.
"""

from __future__ import annotations

import logging
from urllib.parse import urlencode

import httpx

from ..auth.credentials import connected_anywhere
from ..auth.oauth_state import consume_link_state, create_state
from ..auth.org_apps import slack_settings
from ..auth.user_connections import (
    UserTokens, delete_user_connection, get_user_token, save_user_connection,
)
from ..core.exceptions import ConfigurationError, OAuthError, OAuthReauthRequiredError

logger = logging.getLogger(__name__)

#: ``user_connections.provider`` and the state's provider (never ``"slack"``, so a
#: sign-in state can never finish a source connect, or the reverse).
PROVIDER = "slack_user"
#: Post as the asker, find the colleague, open the DM, see the reply land, and
#: download the reply's files once the colleague shares them.
USER_SCOPES = "chat:write,im:write,im:history,files:read,users:read,users:read.email"

_AUTHORIZE_URL = "https://slack.com/oauth/v2/authorize"
_TOKEN_URL = "https://slack.com/api/oauth.v2.access"
_TIMEOUT = 15.0


def connect_url(org_id: str, user_id: str) -> str:
    """Where "Connect Slack" sends the asker. ``ConfigurationError``: no Slack app."""
    settings = slack_settings(org_id)
    if not (settings.client_id and settings.client_secret and settings.redirect_uri):
        raise ConfigurationError("Your company's Slack app isn't set up yet.")
    state = create_state(org_id, PROVIDER, user_id=user_id)
    return f"{_AUTHORIZE_URL}?" + urlencode({
        "client_id": settings.client_id, "user_scope": USER_SCOPES,
        "redirect_uri": settings.redirect_uri, "state": state,
    })


def finish(code: str, state: str) -> None:
    """Exchange the code and keep the token for whoever started the sign-in.
    Raises ``OAuthError`` (bad state, refused, or another Slack workspace)."""
    org_id, user_id = consume_link_state(state, provider=PROVIDER)
    settings = slack_settings(org_id)
    try:
        data = httpx.post(_TOKEN_URL, timeout=_TIMEOUT, data={
            "code": code, "client_id": settings.client_id,
            "client_secret": settings.client_secret, "redirect_uri": settings.redirect_uri,
        }).json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OAuthError("Slack sign-in failed", cause=exc) from exc
    user = (data.get("authed_user") or {}) if data.get("ok") else {}
    team = (data.get("team") or {}).get("id")
    if not (user.get("access_token") and user.get("id") and team):
        raise OAuthError(f"Slack sign-in failed: {data.get('error') or 'no user token'}")
    if team not in {ext for ext, _cfg in connected_anywhere(org_id, "slack") if ext}:
        raise OAuthError("Signed in to a Slack workspace this company has not connected")
    save_user_connection(org_id, user_id, PROVIDER, UserTokens(
        access_token=user["access_token"], external_user_id=f"{team}:{user['id']}",
        external_user_name=team, scopes=tuple((user.get("scope") or "").split(",")),
    ))


def user_token(org_id: str, user_id: str) -> tuple[str, str, str] | None:
    """``(token, team_id, slack_user_id)`` for this person, or None (never signed
    in, or the sign-in broke). A Slack user token does not expire."""
    try:
        stored = get_user_token(org_id, user_id, PROVIDER)
    except (ConfigurationError, OAuthReauthRequiredError):
        return None
    with_ids = _ids(org_id, user_id)
    return (stored.access_token, *with_ids) if with_ids else None


def _ids(org_id: str, user_id: str) -> tuple[str, str] | None:
    from ..auth.user_connections import list_user_connections

    for c in list_user_connections(org_id, user_id):
        if c.provider == PROVIDER and ":" in c.external_user_id:
            team, slack_user = c.external_user_id.split(":", 1)
            return team, slack_user
    return None


def disconnect(org_id: str, user_id: str) -> bool:
    """Revoke the token at Slack (so its DMs stop reaching us), then forget it."""
    found = user_token(org_id, user_id)
    if found:
        try:
            httpx.post("https://slack.com/api/auth.revoke", timeout=_TIMEOUT,
                       headers={"Authorization": f"Bearer {found[0]}"})
        except httpx.HTTPError as exc:  # forgotten anyway: we can no longer use it
            logger.info("askfriend: Slack revoke failed: %s", exc)
    return delete_user_connection(org_id, user_id, PROVIDER)
