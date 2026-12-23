"""Background work for a company runs on whoever's key pays for it.

The follow-up rewrite, the audit, context lines, figures, gap topics and
reports go to the background provider (``routed.PayerKeyProvider``): inside a
question the person's own model when they use it everywhere, else the
company's own model (Admin > Model), else ours. Either way nobody is charged
(``billing="background"``), the company's ``AUX_DAILY_CALLS`` still bounds
ours, and ours is still paced.

The company is named where the work is done (``for_company``), never guessed:
the provider is shared by every company in the process.
"""

from __future__ import annotations

from contextlib import contextmanager


@contextmanager
def for_company(org_id: str | None):
    """Background calls inside this block are that company's work. Inside a
    question of that company, the asker stays the one whose key may pay."""
    from .routed import _ORG, _USER, payer_keys

    user_id = _USER.get() if _ORG.get() == org_id else None
    with payer_keys(org_id, user_id):
        yield
