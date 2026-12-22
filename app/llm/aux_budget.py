"""A company's daily allowance of background-model calls.

We pay for the background model, so one company's first big sync must not spend
the whole day's quota. A company on its OWN key has no cap here: its admin's
limits are the only ones. A token bucket holding ``aux_daily_calls`` that refills
over 24 hours is a rolling day, in the shared rate limiter (Redis when set).
Past it, ingest leaves the work for a later sync (``documents.context_pending``,
unchecked tables) and a question skips its extra steps; the answer itself is
never refused. A limiter fault lets the call through, like every other limit.
"""

from __future__ import annotations

import logging

from ..config.settings import LLMPacingSettings
from ..core.exceptions import AuxBudgetExhausted, RateLimiterError
from ..ratelimit.base import Bucket
from ..ratelimit.factory import build_rate_limiter

logger = logging.getLogger(__name__)

_MINUTES_A_DAY = 24 * 60


def _own_key(org_id: str) -> bool:
    """A company on its own key is limited only by its admin: no cap of ours."""
    from .org_model import has_own_model

    return has_own_model(org_id)


def _bucket(org_id: str, per_day: int) -> Bucket:
    return Bucket(f"aux:{org_id}", burst=per_day, per_minute=per_day / _MINUTES_A_DAY)


def take(org_id: str | None, calls: int = 1) -> bool:
    """Take ``calls`` from the company's day, all or none. True = go ahead."""
    per_day = LLMPacingSettings.from_env().aux_daily_calls
    if not org_id or per_day <= 0 or _own_key(org_id):
        return True
    try:
        decision = build_rate_limiter().take(
            [_bucket(org_id, per_day)], need=calls, spend=calls
        )
    except RateLimiterError:
        logger.warning("aux budget: limiter fault; letting the call through", exc_info=True)
        return True
    if not decision.allowed:
        logger.info("aux budget: org %s spent its %s background calls today", org_id, per_day)
    return decision.allowed


def spent(org_id: str | None) -> bool:
    """True when not even one call is left (read only; a fault reads as not spent)."""
    per_day = LLMPacingSettings.from_env().aux_daily_calls
    if not org_id or per_day <= 0 or _own_key(org_id):
        return False
    try:
        [level] = build_rate_limiter().levels([_bucket(org_id, per_day)])
    except RateLimiterError:
        return False
    return level < 1


def require(org_id: str | None, calls: int = 1) -> None:
    """``take``, raising ``AuxBudgetExhausted`` when refused."""
    if not take(org_id, calls):
        raise AuxBudgetExhausted(f"background-model calls for today are spent ({org_id})")
