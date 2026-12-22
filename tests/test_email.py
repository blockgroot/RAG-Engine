"""Email dispatch: console / smtp / resend / sendgrid / gmail. No live network."""

from __future__ import annotations

import pytest

from app.auth.email import _dispatch
from app.config.settings import EmailSettings
from app.core.exceptions import ConfigurationError, ProviderError


def test_resend_posts_to_https_api(monkeypatch):
    captured: dict = {}

    class _Response:
        status_code = 200
        text = '{"id":"re_test"}'

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return _Response()

    monkeypatch.setattr("app.auth.email.httpx.Client", _Client)

    settings = EmailSettings(
        sender="resend",
        smtp_from="Handbook <beth.t@example.com>",
        resend_api_key="re_test_key",
    )
    _dispatch("owner@example.com", "Subject", "plain body", settings, html_body="<p>hi</p>")

    assert captured["url"] == "https://api.resend.com/emails"
    assert captured["headers"]["Authorization"] == "Bearer re_test_key"
    assert captured["json"]["to"] == ["owner@example.com"]
    assert captured["json"]["html"] == "<p>hi</p>"
    assert captured["json"]["text"] == "plain body"


def test_resend_requires_api_key():
    settings = EmailSettings(sender="resend", smtp_from="noreply@example.com")
    with pytest.raises(ConfigurationError, match="EMAIL_RESEND_API_KEY"):
        _dispatch("a@b.com", "s", "b", settings)


def test_smtp_unreachable_names_render_free_block(monkeypatch):
    def _boom(*args, **kwargs):
        raise OSError(101, "Network is unreachable")

    monkeypatch.setattr("app.auth.email.smtplib.SMTP", _boom)
    settings = EmailSettings(
        sender="smtp",
        smtp_host="smtp.gmail.com",
        smtp_from="a@b.com",
    )
    with pytest.raises(ProviderError, match="blocks outbound SMTP"):
        _dispatch("a@b.com", "s", "b", settings)


def test_unknown_sender_rejected():
    with pytest.raises(ConfigurationError, match="resend"):
        _dispatch("a@b.com", "s", "b", EmailSettings(sender="pigeon"))


def test_resend_surfaces_provider_error_body(monkeypatch):
    class _Response:
        status_code = 403
        text = "domain not verified"

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            return _Response()

    monkeypatch.setattr("app.auth.email.httpx.Client", _Client)
    settings = EmailSettings(
        sender="resend",
        smtp_from="me@example.com",
        resend_api_key="re_x",
    )
    with pytest.raises(ProviderError, match="domain not verified"):
        _dispatch("a@b.com", "s", "b", settings)


def test_sendgrid_posts_to_https_api(monkeypatch):
    """Unlike Resend's sandbox sender (restricted to the account's own inbox
    until a domain is verified), a verified SendGrid Single Sender can
    deliver to any recipient — this is the free, no-domain path used to fix
    magic links never reaching real admins/employees."""
    captured: dict = {}

    class _Response:
        status_code = 202
        text = ""

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return _Response()

    monkeypatch.setattr("app.auth.email.httpx.Client", _Client)

    settings = EmailSettings(
        sender="sendgrid",
        smtp_from="Handbook <beth.t@example.com>",
        sendgrid_api_key="SG_test_key",
    )
    _dispatch("admin@othercompany.com", "Subject", "plain body", settings, html_body="<p>hi</p>")

    assert captured["url"] == "https://api.sendgrid.com/v3/mail/send"
    assert captured["headers"]["Authorization"] == "Bearer SG_test_key"
    assert captured["json"]["personalizations"] == [{"to": [{"email": "admin@othercompany.com"}]}]
    assert captured["json"]["from"] == {"email": "beth.t@example.com", "name": "Handbook"}
    assert {"type": "text/plain", "value": "plain body"} in captured["json"]["content"]
    assert {"type": "text/html", "value": "<p>hi</p>"} in captured["json"]["content"]


def test_sendgrid_requires_api_key():
    settings = EmailSettings(sender="sendgrid", smtp_from="noreply@example.com")
    with pytest.raises(ConfigurationError, match="EMAIL_SENDGRID_API_KEY"):
        _dispatch("a@b.com", "s", "b", settings)


def test_sendgrid_requires_from_address():
    settings = EmailSettings(sender="sendgrid", sendgrid_api_key="SG_x")
    with pytest.raises(ConfigurationError, match="EMAIL_SMTP_FROM"):
        _dispatch("a@b.com", "s", "b", settings)


def test_sendgrid_surfaces_provider_error_body(monkeypatch):
    class _Response:
        status_code = 403
        text = "sender identity not verified"

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            return _Response()

    monkeypatch.setattr("app.auth.email.httpx.Client", _Client)
    settings = EmailSettings(
        sender="sendgrid",
        smtp_from="me@example.com",
        sendgrid_api_key="SG_x",
    )
    with pytest.raises(ProviderError, match="sender identity not verified"):
        _dispatch("a@b.com", "s", "b", settings)


def test_sendgrid_takes_a_display_name_in_the_from_address(monkeypatch):
    """SendGrid wants the name in its own field; "Handbook <a@b.com>" sent
    whole as the email is rejected."""
    sent: list = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, headers=None, json=None):
            sent.append(json["from"])
            return type("R", (), {"status_code": 202, "text": ""})()

    monkeypatch.setattr("app.auth.email.httpx.Client", _Client)
    for value in ("Handbook <ops@example.com>", "ops@example.com"):
        _dispatch("a@b.com", "s", "b", EmailSettings(
            sender="sendgrid", sendgrid_api_key="SG_x", smtp_from=value))
    assert sent == [{"email": "ops@example.com", "name": "Handbook"},
                    {"email": "ops@example.com"}]


def _gmail_client(calls: list, token_status: int = 200):
    class _Response:
        def __init__(self, status, body):
            self.status_code, self._body, self.text = status, body, str(body)

        def json(self):
            return self._body

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None, data=None):
            calls.append({"url": url, "headers": headers, "json": json, "data": data})
            if "oauth2" in url:
                return _Response(token_status, {"access_token": "ya29.x"} if token_status == 200 else {"error": "invalid_grant"})
            return _Response(200, {"id": "m1"})

    return _Client


_GMAIL = dict(
    sender="gmail",
    smtp_from="Handbook <hbook@example.com>",
    gmail_client_id="cid",
    gmail_client_secret="secret",
    gmail_refresh_token="rt",
)


def test_gmail_sends_over_https_with_a_fresh_access_token(monkeypatch):
    """Render's free tier blocks SMTP; the Gmail API is HTTPS. The refresh token
    buys an access token, and the message goes as base64url MIME."""
    import base64
    from email import message_from_bytes

    calls: list = []
    monkeypatch.setattr("app.auth.email.httpx.Client", _gmail_client(calls))
    _dispatch("a@b.com", "Sign in", "plain", EmailSettings(**_GMAIL), html_body="<p>hi</p>", reply_to="x@y.com")

    assert calls[0]["url"] == "https://oauth2.googleapis.com/token"
    assert calls[0]["data"]["refresh_token"] == "rt"
    assert calls[1]["url"] == "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
    assert calls[1]["headers"]["Authorization"] == "Bearer ya29.x"
    sent = message_from_bytes(base64.urlsafe_b64decode(calls[1]["json"]["raw"]))
    assert (sent["To"], sent["From"], sent["Reply-To"], sent["Subject"]) == (
        "a@b.com", "Handbook <hbook@example.com>", "x@y.com", "Sign in")
    assert sent.is_multipart()


def test_gmail_revoked_grant_sends_nothing(monkeypatch):
    calls: list = []
    monkeypatch.setattr("app.auth.email.httpx.Client", _gmail_client(calls, token_status=400))
    with pytest.raises(ProviderError, match="refresh token"):
        _dispatch("a@b.com", "S", "b", EmailSettings(**_GMAIL))
    assert len(calls) == 1  # never reached the send endpoint


def test_gmail_requires_its_credentials():
    with pytest.raises(ConfigurationError, match="EMAIL_GMAIL_REFRESH_TOKEN"):
        _dispatch("a@b.com", "S", "b", EmailSettings(sender="gmail", smtp_from="a@b.com"))
