"""The asker's own Slack sign-in: user scopes only (it posts as them and sees
the reply), only into a Slack workspace their company connected, bound to
whoever started it, and routed apart from a source connect on the shared
callback."""

from __future__ import annotations

from dataclasses import replace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.askfriend import slack_link
from app.auth.oauth_state import create_state
from app.config.settings import SlackSettings
from .ask_friend_support import make_org, make_user
from .conftest import requires_db

pytestmark = requires_db


class _Resp:
    def __init__(self, body: dict) -> None:
        self._body = body

    def json(self) -> dict:
        return self._body


@pytest.fixture
def person(org_cleanup, monkeypatch):
    org = make_org()
    org_cleanup.append(org)
    settings = replace(SlackSettings.from_env(), client_id="cid", client_secret="sec",
                       redirect_uri="https://hb.example/api/auth/slack/callback")
    monkeypatch.setattr(slack_link, "slack_settings", lambda org_id: settings)
    monkeypatch.setattr(slack_link, "connected_anywhere", lambda org_id, provider: [("T1", {})])
    return {"org": org, "user": make_user(org, name="Sana")}


def _slack_answers(monkeypatch, team: str = "T1"):
    monkeypatch.setattr(slack_link.httpx, "post", lambda url, timeout=None, data=None, headers=None: _Resp({
        "ok": True, "team": {"id": team},
        "authed_user": {"id": "U_ME", "access_token": "xoxp-1", "scope": slack_link.USER_SCOPES},
    }))


def test_connect_asks_for_user_scopes_only(person):
    url = slack_link.connect_url(person["org"], person["user"])
    query = parse_qs(urlparse(url).query)
    assert query["user_scope"] == [slack_link.USER_SCOPES] and "scope" not in query
    assert "im:history" in slack_link.USER_SCOPES and "chat:write" in slack_link.USER_SCOPES


def test_finish_keeps_the_token_for_whoever_started(person, monkeypatch):
    _slack_answers(monkeypatch)
    state = create_state(person["org"], slack_link.PROVIDER, user_id=person["user"])
    slack_link.finish("code", state)
    assert slack_link.user_token(person["org"], person["user"]) == ("xoxp-1", "T1", "U_ME")


def test_another_slack_workspace_is_refused(person, monkeypatch):
    from app.core.exceptions import OAuthError

    _slack_answers(monkeypatch, team="T_PERSONAL")
    state = create_state(person["org"], slack_link.PROVIDER, user_id=person["user"])
    with pytest.raises(OAuthError):
        slack_link.finish("code", state)
    assert slack_link.user_token(person["org"], person["user"]) is None


def test_a_source_connect_state_cannot_finish_a_sign_in(person, monkeypatch):
    from app.core.exceptions import OAuthError

    _slack_answers(monkeypatch)
    with pytest.raises(OAuthError):
        slack_link.finish("code", create_state(person["org"], "slack", user_id=person["user"]))


def test_shared_callback_routes_a_sign_in_to_the_account_page(person, monkeypatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-jwt-secret-do-not-use-in-prod")
    monkeypatch.setenv("FRONTEND_URL", "https://hb.example")
    _slack_answers(monkeypatch)
    from app.api.main import create_app

    state = create_state(person["org"], slack_link.PROVIDER, user_id=person["user"])
    r = TestClient(create_app()).get(f"/auth/slack/callback?code=c&state={state}", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"].endswith("/account?linked=slack")


def test_disconnect_forgets_the_token(person, monkeypatch):
    _slack_answers(monkeypatch)
    slack_link.finish("code", create_state(person["org"], slack_link.PROVIDER, user_id=person["user"]))
    assert slack_link.disconnect(person["org"], person["user"]) is True
    assert slack_link.user_token(person["org"], person["user"]) is None
