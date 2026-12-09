"""What a member may chart.

Membership is the security boundary: a join against ``workspace_members``,
never a filter applied afterwards.
"""

from __future__ import annotations

from ..core.exceptions import AuthError
from ..workspaces.store import assert_member

#: How far back a dashboard / Ask chart looks, per period. Not the same as
#: the bucket size: a weekly view of one week is a single bar.
WINDOW_DAYS = {"day": 45, "week": 84, "month": 365, "quarter": 730}


def may_see_metric(metric, *, role: str, workspace_id: str | None, org_id: str, user_id: str) -> bool:
    """Whether this caller may see an ``owners_only`` metric: an org admin
    anywhere, a space owner in their space. The caller checks membership."""
    if not metric.owners_only:
        return True
    if role == "admin":
        return True
    if workspace_id is None:
        return False
    try:
        return assert_member(workspace_id, org_id, user_id) == "owner"
    except AuthError:
        return False
