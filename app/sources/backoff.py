"""Wait and retry when Drive or Linear refuse a SYNC call for rate or overload.

Why: a provider's limit is per connection and shared by sync and live reads, so a
sync meets it. Failing a run on the first 429 fails what a short wait would finish.
Exponential waits, never sooner than the provider's ``Retry-After``, plus jitter so
workers refused together do not retry together (Notion's docs warn of that spike).

Sync only: nobody is waiting. A live read never sleeps; it falls back to the
stored copy (``livetools``). These adapters only read, so a retry repeats a read.
Notion's SDK (>=3.1) does this itself; ``sources.notion`` passes it these limits.
"""

from __future__ import annotations

import logging
import random
import time
from typing import Callable

import httpx

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
#: Longest single wait. Two admin screens (check for changes, Linear's team picker)
#: list through an adapter while someone waits, so the worst case stays ~2 minutes.
#: Linear's bucket is hourly: past the attempts we give up and fail, as before.
MAX_WAIT_SECONDS = 30.0
_RETRY_STATUS = frozenset({429, 500, 502, 503, 504, 529})
#: Drive reports a rate limit as a 403 and Linear as a 400; only the body says so.
#: ``dailyLimitExceeded`` is left out: waiting a minute does not lift it.
_RATE_MARKERS = (b"rateLimitExceeded", b"userRateLimitExceeded", b"RATELIMITED")


def _body(response) -> bytes:
    try:
        return response.read()
    except Exception:  # noqa: BLE001 - a body we cannot read is not a rate limit
        return b""


def _host(response) -> str:
    try:
        return response.request.url.host
    except Exception:  # noqa: BLE001 - httpx raises when no request is attached
        return "?"


def should_retry(response) -> bool:
    status = response.status_code
    if status in _RETRY_STATUS:
        return True
    return status in (400, 403) and any(m in _body(response) for m in _RATE_MARKERS)


def wait_seconds(response, attempt: int) -> float:
    raw = (getattr(response, "headers", None) or {}).get("Retry-After")
    try:
        base = float(raw) if raw else 2.0 ** attempt
    except ValueError:
        base = 2.0 ** attempt
    return min(max(base, 0.0) + random.uniform(0, 1), MAX_WAIT_SECONDS)


def retry(send: Callable[[], httpx.Response], *, sleep=time.sleep) -> httpx.Response:
    """``send()`` until it is not a rate/overload refusal, at most ``MAX_ATTEMPTS``.
    The last refusal is returned as is, so the caller's own error handling applies."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        response = send()
        if attempt == MAX_ATTEMPTS or not should_retry(response):
            return response
        wait = wait_seconds(response, attempt)
        logger.warning(
            "sync refused for rate/overload: host=%s status=%s attempt=%s wait=%.1fs",
            _host(response), response.status_code, attempt, wait,
        )
        close = getattr(response, "close", None)
        if close:
            close()
        sleep(wait)
    raise AssertionError("unreachable")

