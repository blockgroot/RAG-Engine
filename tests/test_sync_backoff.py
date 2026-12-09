"""Sync waits out rate limits instead of failing, and Notion never stores a page
short of a table without saying so (``app/sources/backoff.py``)."""

from __future__ import annotations

import httpx
import pytest

from app.sources import backoff


def _replies(*responses):
    it = iter(responses)
    return lambda: next(it)


def test_honours_retry_after_then_succeeds():
    waits = []
    out = backoff.retry(
        _replies(httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200)),
        sleep=waits.append,
    )
    assert out.status_code == 200
    assert len(waits) == 1 and 3 <= waits[0] <= 4  # never sooner; jitter under a second


@pytest.mark.parametrize("status, body, retried", [
    (403, b'{"error":{"errors":[{"reason":"userRateLimitExceeded"}]}}', True),  # Drive
    (400, b'{"errors":[{"extensions":{"code":"RATELIMITED"}}]}', True),         # Linear
    (403, b'{"error":{"errors":[{"reason":"forbidden"}]}}', False),             # real 403
    (403, b'{"error":{"errors":[{"reason":"dailyLimitExceeded"}]}}', False),    # a wait won't lift it
    (404, b"", False),
    (503, b"", True),
])
def test_what_counts_as_rate_or_overload(status, body, retried):
    waits = []
    backoff.retry(_replies(httpx.Response(status, content=body), httpx.Response(200)), sleep=waits.append)
    assert bool(waits) is retried


def test_gives_up_after_max_attempts_with_the_last_refusal():
    waits = []
    out = backoff.retry(lambda: httpx.Response(429), sleep=waits.append)
    assert out.status_code == 429
    assert len(waits) == backoff.MAX_ATTEMPTS - 1
    assert all(w <= backoff.MAX_WAIT_SECONDS for w in waits)


def test_drive_sync_listing_survives_a_429(monkeypatch):
    from app.sources import google_drive

    req = httpx.Request("GET", "https://www.googleapis.com/drive/v3/files")
    replies = iter([httpx.Response(429, request=req), httpx.Response(200, json={"files": []}, request=req)])
    monkeypatch.setattr(google_drive.httpx, "get", lambda *a, **k: next(replies))
    monkeypatch.setattr(backoff.time, "sleep", lambda s: None)
    adapter = google_drive.GoogleDriveAdapter.__new__(google_drive.GoogleDriveAdapter)
    adapter._token, adapter._timeout = "t", 1.0
    assert adapter._list_children("folder") == {"files": []}


class _Refused(Exception):
    def __init__(self, status):
        self.status = status


def _notion_with_database(error):
    from app.sources.notion import NotionAdapter

    def query(**kw):
        raise error

    adapter = NotionAdapter.__new__(NotionAdapter)
    adapter._client = type("C", (), {"databases": type("D", (), {"query": staticmethod(query)})()})()
    return adapter


def test_notion_unreadable_database_is_said_in_the_text():
    lines = _notion_with_database(_Refused(404))._database_lines("db1", "Leads")
    assert any("could not be read" in line and "Leads" in line for line in lines)


@pytest.mark.parametrize("status", [429, 502])
def test_notion_rate_limited_database_fails_the_page(status):
    with pytest.raises(_Refused):
        _notion_with_database(_Refused(status))._database_lines("db1", "Leads")
