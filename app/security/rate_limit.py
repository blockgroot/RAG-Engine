"""Which rate limits a request takes (the counting is ``app/ratelimit``).

* Every API call: the person's request bucket, or the IP's when signed out
  (``limit_request``, a dependency on every router a person calls).
* A question, which costs the model (chat, Agent, charts,
  Slack): the person's question bucket AND their company's, taken together
  (``limit_question``). The company's grows with its members: every company
  shares one AI account, and per-person limits alone let a large company use
  all of it.
* AI usage (``ai_spend.py``): a question is refused once the person's or the
  company's tokens this minute for the answering model, or dollars today, run
  out; what each model call really used is charged afterwards, at the provider.
* Anything that sends an email (login link, email change): its own small
  bucket, per IP or person (``limit_email``).
* Ask a friend notes and answer suggestions: a person's few a day
  (``limit_ask_friend``).

And places, for answers being written at once (``take_place``): a person's
own few, and everyone's shared cap. Shared across servers in Redis.

Every refusal is logged with the limit that refused it (never the question,
never an address): that log is how the numbers get tuned.

A limiter fault lets the request through and logs an error: the limiter must
never be what takes the product down.
"""

from __future__ import annotations

import logging
import math
import time
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from ..config.settings import LLMSettings, RateLimitSettings
from ..core.exceptions import AuthError, RateLimiterError
from ..db.connection import get_connection
from ..ratelimit import Bucket, Decision, build_rate_limiter
from .ai_spend import COMPANY, OWN, admin_buckets, billing_of, charge_to, own_buckets, spend_buckets, token_buckets
from .client_ip import resolve_client_ip

logger = logging.getLogger(__name__)

# A place a dead server never gives back frees itself after this. Longer than
# any answer takes to write.
PLACE_LEASE_SECONDS = 300

# Members change rarely; counting them on every question would be a query per
# question.
_MEMBER_COUNT_TTL_SECONDS = 300
_member_counts: dict[str, tuple[float, int]] = {}


# A spend bucket must hold more than this to start a question: "not empty".
_SPEND_NEED = 0.0001


def refusal_message(retry_after: float, refused_by: str = "") -> str:
    if refused_by.startswith("ai:user:o"):
        return (f"You've reached the limit you set for your own model. "
                f"Please try again in {_wait(retry_after)}, or change it in Your own model.")
    if refused_by.startswith(("ai:user:a", "ai:org:a")):
        return (f"You've reached the AI usage limit your company set. "
                f"Please try again in {_wait(retry_after)}.")
    if refused_by.startswith("ai:"):
        return f"You've reached the AI usage limit for now. Please try again in {_wait(retry_after)}."
    seconds = max(1, math.ceil(retry_after))
    unit = "second" if seconds == 1 else "seconds"
    return f"Too many requests. Please try again in {seconds} {unit}."


def _wait(seconds: float) -> str:
    """A spend limit refills over minutes or hours, so say it in those."""
    if seconds < 90:
        n, unit = max(1, math.ceil(seconds)), "second"
    elif seconds < 90 * 60:
        n, unit = math.ceil(seconds / 60), "minute"
    else:
        n, unit = math.ceil(seconds / 3600), "hour"
    return f"{n} {unit}" + ("" if n == 1 else "s")


def question_decision(
    user_id: str,
    org_id: str,
    *,
    model: str | None = None,
    settings: RateLimitSettings | None = None,
) -> Decision:
    """The person's and the company's AI usage (this model's tokens this
    minute, and dollars today), then their question buckets. ``model`` is the
    one the asker picked; None is the default answering model.

    Spend is only checked here (not taken): the answer is charged what it
    really cost as it runs. Returns the decision rather than raising, for
    Slack, which answers in the thread instead of with an HTTP status.
    """
    settings = settings or RateLimitSettings.from_env()
    # Routes that answer in this context (charts, Slack) are
    # charged to this person; streams set it again where they answer.
    charge_to(user_id, org_id)
    # Whose key answers decides which limits apply (``ai_spend``).
    billing = billing_of(model)
    if billing == COMPANY:
        # The company's own key: only the limits its admin set, never ours.
        usage = admin_buckets(user_id, org_id)
    elif billing == OWN:
        # A person's own key: only the limits they set themselves.
        usage = own_buckets(user_id, org_id)
    else:
        ins, outs = token_buckets(user_id, org_id, model or LLMSettings.from_env().model, settings)
        usage = ins + outs + spend_buckets(user_id, org_id, settings)
    spend = _take(usage, settings, need=_SPEND_NEED, spend=0.0)
    if not spend.allowed:
        return spend
    org_rate = max(
        float(settings.org_questions_min),
        settings.org_questions_per_member * _member_count(org_id),
    )
    return _take(
        [
            Bucket(f"q:user:{user_id}", settings.question_burst, settings.questions_per_minute),
            Bucket(f"q:org:{org_id}", math.ceil(org_rate), org_rate),
        ],
        settings,
    )


def usage(
    user_id: str,
    org_id: str,
    model: str | None = None,
    settings: RateLimitSettings | None = None,
) -> dict:
    """How much of today's AI use is left, for the ring beside the model menu:
    the tightest DAILY limit on whoever's key answers ``model`` (minute limits
    are bursts, not a day's use). A share, never dollars. ``{"limited": False}``
    when nothing limits it (a key with no limit set, budgets off) or the store
    cannot be read. Read only.
    """
    settings = settings or RateLimitSettings.from_env()
    billing = billing_of(model)
    if billing == COMPANY:
        buckets = admin_buckets(user_id, org_id, daily_only=True)
    elif billing == OWN:
        buckets = [b for b in own_buckets(user_id, org_id) if ":oday:" in b.key]
    else:
        buckets = spend_buckets(user_id, org_id, settings)
    if not settings.enabled or not buckets:
        return {"limited": False}
    try:
        levels = build_rate_limiter(settings).levels(buckets)
    except RateLimiterError as exc:
        logger.error("Could not read AI usage: %s", exc.cause or exc)
        return {"limited": False}
    left, level, bucket = min(
        (max(0.0, lvl) / b.burst, lvl, b) for lvl, b in zip(levels, buckets)
    )
    return {
        "limited": True,
        "left": round(left, 3),
        # Whose day ran lowest: the company's shows when colleagues used it up.
        "whose": "company" if bucket.key.startswith("ai:org:") else "person",
        # Seconds until a question is let through again; 0 while it is.
        "retry_after": round((_SPEND_NEED - level) * 60 / bucket.per_minute)
        if level < _SPEND_NEED else 0,
    }


#: Said wherever a question cannot be answered because no model is connected:
#: the admin can fix it; anyone else can ask them (or, with own keys on, add theirs).
NO_MODEL_ADMIN = ("Connect your company's AI model first. Add its key in Admin › Model "
                  "and everyone can start asking.")
NO_MODEL_MEMBER = ("Your company hasn't connected an AI model yet. Your admins have a "
                   "reminder to add one.")


#: A company key is saved but the admin has turned none of its models on yet.
NONE_ON_ADMIN = ("Your company's key is connected, but no model is turned on. Choose which "
                 "models your team can use in Admin › Model.")
NONE_ON_MEMBER = ("Your company hasn't turned on an AI model yet. Your admins have a "
                  "reminder.")
#: Added to a member's message only while own keys are on (``OWN_KEYS_ENABLED``).
OWN_KEY_HINT = " Meanwhile you can use your own key in Account › Your own model."


def company_key_saved(org_id: str | None) -> bool:
    """A company key is saved, with or without a model turned on. A read fault is False."""
    from ..llm.org_model import get_org_model_summary

    try:
        return bool(org_id) and get_org_model_summary(org_id) is not None
    except Exception:  # noqa: BLE001 - only picks which message is said
        return False


def no_model_message(role: str | None, org_id: str | None = None) -> str:
    from ..llm.own_model import own_keys_on

    if role == "admin":
        return NONE_ON_ADMIN if company_key_saved(org_id) else NO_MODEL_ADMIN
    member = NONE_ON_MEMBER if company_key_saved(org_id) else NO_MODEL_MEMBER
    return member + OWN_KEY_HINT if own_keys_on() else member


def require_model(session) -> None:
    """409 before any work when nothing can answer (Handbook's model off, and
    no company or personal key): never a question that fails halfway."""
    from ..llm.routed import model_available

    if not model_available(session.org_id, session.user_id):
        raise HTTPException(status_code=409, detail=no_model_message(session.role, session.org_id))


def limit_question(session, model: str | None = None) -> None:
    require_model(session)
    _raise_if_refused(question_decision(session.user_id, session.org_id, model=model))


def limit_email(key: str) -> None:
    """``key`` is ``ip:<address>`` for a signed-out caller, ``user:<id>`` otherwise."""
    settings = RateLimitSettings.from_env()
    _raise_if_refused(
        _take([Bucket(f"email:{key}", settings.email_burst, settings.emails_per_minute)], settings)
    )


def limit_ask_friend(user_id: str) -> None:
    """Ask a friend: a person's notes and answer suggestions a day, so it cannot
    be used to spam colleagues."""
    settings = RateLimitSettings.from_env()
    per_day = settings.ask_friend_per_day
    _raise_if_refused(
        _take([Bucket(f"askfriend:user:{user_id}", per_day, per_day / 1440)], settings)
    )


def limit_request(request: Request) -> None:
    """Router dependency: every call, per person, or per IP when signed out.

    Reads the session's signed claims only (no database): a revoked session is
    still that person for counting, and the route itself refuses it.
    """
    from ..api.deps import SESSION_COOKIE_NAME
    from ..auth.session import decode_session_token

    who = f"ip:{resolve_client_ip(request)}"
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if token:
        try:
            who = f"user:{decode_session_token(token).user_id}"
        except AuthError:
            pass
    settings = RateLimitSettings.from_env()
    _raise_if_refused(
        _take([Bucket(f"req:{who}", settings.request_burst, settings.requests_per_minute)], settings)
    )


def report_store(settings: RateLimitSettings | None = None) -> str:
    """Log, once at startup, where rate limits are counted, and return it.

    Working Redis is otherwise silent (only failures log), so a deploy could
    not show that ``REDIS_URL`` took effect. Logged as a warning because only
    warnings and above reach the host's log. The host only, never the URL:
    it carries the password.
    """
    settings = settings or RateLimitSettings.from_env()
    if not settings.enabled:
        line = "Rate limits: switched off (RATE_LIMIT_ENABLED=false)"
    elif not settings.redis_url:
        line = "Rate limits: REDIS_URL is not set, each server is counting on its own"
    else:
        parts = urlsplit(settings.redis_url)
        where = f"{parts.hostname}:{parts.port or 6379}"
        try:
            build_rate_limiter(settings).take([Bucket("startup-check", 1, 60)])
            line = f"Rate limits: Redis at {where}, connected"
        except RateLimiterError as exc:
            line = (
                f"Rate limits: Redis at {where} NOT reachable ({exc.cause or exc}); "
                "requests go ahead without limits until it is"
            )
    logger.warning(line)
    return line


def take_place(
    key: str, limit: int, settings: RateLimitSettings, *, log_refusal: bool = True
) -> str | None:
    """Hold one of ``limit`` places. None: all are held. "": not tracked (the
    cap is off, or the store failed and the request goes ahead).

    A waiter retries every quarter second; only its first refusal is logged
    (``log_refusal=False`` on the retries), or one person waiting 30 s wrote
    120 lines and the refusal counts no longer counted people."""
    if limit <= 0:
        return ""
    try:
        token = build_rate_limiter(settings).acquire(key, limit, PLACE_LEASE_SECONDS)
    except RateLimiterError as exc:
        logger.error("Rate limiter unavailable, answer let through: %s", exc.cause or exc)
        return ""
    if token is None and log_refusal:
        logger.warning("rate limit refused: limit=%s", _describe(key))
    return token


def give_back_place(key: str, token: str | None, settings: RateLimitSettings) -> None:
    if not token:
        return
    try:
        build_rate_limiter(settings).release(key, token)
    except RateLimiterError as exc:
        # The lease frees it.
        logger.warning("Could not release rate-limit place %s: %s", _describe(key), exc)


def _take(
    buckets: list[Bucket], settings: RateLimitSettings, *, need: float = 1.0, spend: float = 1.0
) -> Decision:
    if not settings.enabled or not buckets:
        return Decision(allowed=True)
    try:
        decision = build_rate_limiter(settings).take(buckets, need=need, spend=spend)
    except RateLimiterError as exc:
        logger.error("Rate limiter unavailable, request let through: %s", exc.cause or exc)
        return Decision(allowed=True)
    if not decision.allowed:
        logger.warning(
            "rate limit refused: limit=%s retry_after=%ss",
            _describe(decision.refused_by),
            max(1, math.ceil(decision.retry_after)),
        )
    return decision


# Bucket key prefix -> the limit's name in the refusal log.
_LIMIT_NAMES = {
    "q:user": "question:person",
    "q:org": "question:company",
    "email:user": "email:person",
    "email:ip": "email:ip",
    "req:user": "request:person",
    "req:ip": "request:ip",
    "answers:user": "answers-at-once:person",
    "ai:user:tin": "ai-tokens:person-input-minute",
    "ai:user:tout": "ai-tokens:person-output-minute",
    "ai:org:tin": "ai-tokens:company-input-minute",
    "ai:org:tout": "ai-tokens:company-output-minute",
    "ai:user:day": "ai-spend:person-day",
    "ai:org:day": "ai-spend:company-day",
    "ai:user:amin": "ai-admin:person-tokens-minute",
    "ai:user:aday": "ai-admin:person-tokens-day",
    "ai:org:amin": "ai-admin:company-tokens-minute",
    "ai:org:aday": "ai-admin:company-tokens-day",
    "ai:user:omin": "ai-own:person-tokens-minute",
    "ai:user:oday": "ai-own:person-tokens-day",
}


def _describe(key: str) -> str:
    """The limit's name and whose it is, for the log. An IP address is left
    out: it says nothing about the numbers and is personal data."""
    if key == "answers:all":
        return "answers-at-once:all"
    # By prefix, not by splitting: an IPv6 address is full of colons.
    for prefix, name in _LIMIT_NAMES.items():
        if key.startswith(prefix + ":"):
            if prefix.endswith(":ip"):
                return name
            return f"{name} {prefix.split(':')[1]}={key[len(prefix) + 1:]}"
    return "unknown"


def _raise_if_refused(decision: Decision) -> None:
    if decision.allowed:
        return
    raise HTTPException(
        status_code=429,
        detail=refusal_message(decision.retry_after, decision.refused_by),
        headers={"Retry-After": str(max(1, math.ceil(decision.retry_after)))},
    )


def _member_count(org_id: str) -> int:
    now = time.monotonic()
    cached = _member_counts.get(org_id)
    if cached and now - cached[0] < _MEMBER_COUNT_TTL_SECONDS:
        return cached[1]
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT count(*) FROM users WHERE org_id = %s", (org_id,)
            ).fetchone()
        count = int(row[0]) if row else 0
    except Exception as exc:  # noqa: BLE001 - sizing must never refuse a question
        # The company's minimum applies; the next question tries again.
        logger.warning("Could not count members of org %s: %s", org_id, exc)
        return 0
    _member_counts[org_id] = (now, count)
    return count
