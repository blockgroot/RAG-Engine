"""Noticing the colleague's reply to a note, the moment Slack reports it.

Slack cannot send only one DM: once a person signs in (``slack_link``), every DM
message of theirs reaches ``/slack/events``. This keeps ONE kind, a message from
the colleague, in a DM a note went into, after that note, within
``REPLY_WATCH_DAYS``, and records only that it came, when, and a link. Everything
else is dropped on arrival: nothing else is stored or logged, ever. The reply's
text is read again only to offer the colleague to share the messages that answer
(``answers``), kept only until they decide; the watch ends once that offer exists.
"""

from __future__ import annotations

import logging

from ..memory.conversations import AskFriendWatch, ask_friend_watches, record_ask_friend_reply
from ..sources.slack_utils import permalink
from . import slack_link

logger = logging.getLogger(__name__)

#: A reply that is a plain message, a file, or a thread reply also sent to the DM.
_REPLY_SUBTYPES = (None, "file_share", "thread_broadcast")


def is_dm_message(event: dict) -> bool:
    """A message in a Slack DM (``D…``); edits may omit ``channel_type``."""
    if event.get("type") != "message":
        return False
    kind = event.get("channel_type")
    return kind == "im" or (kind is None and str(event.get("channel") or "").startswith("D"))


def watching(org_id: str, team_id: str, event: dict) -> list[AskFriendWatch]:
    """The notes waiting in this event's DM (usually none: one indexed query)."""
    channel = str(event.get("channel") or "")
    if not (org_id and team_id and channel):
        return []
    return ask_friend_watches(org_id, f"{team_id}:{channel}")


def _is_reply(event: dict, watch: AskFriendWatch) -> bool:
    record = watch.record
    if event.get("subtype") not in _REPLY_SUBTYPES or event.get("bot_id"):
        return False
    if not record.get("to_slack") or event.get("user") != record["to_slack"]:
        return False  # the asker's own note, or anyone else
    try:
        return float(event.get("ts") or 0) > float(record.get("after") or 0)
    except (TypeError, ValueError):
        return False


def record_replies(org_id: str, event: dict, watches: list[AskFriendWatch]) -> int:
    """Record the reply for each note it answers. Runs after Slack was acked."""
    recorded = 0
    for watch in watches:
        if not _is_reply(event, watch):
            continue
        mine = slack_link.user_token(org_id, watch.user_id)
        if "replied_at" not in watch.record:   # the first reply: the asker hears of it
            link = permalink(mine[0], str(event.get("channel")), str(event.get("ts"))) if mine else None
            if record_ask_friend_reply(conversation_id=watch.conversation_id, org_id=org_id,
                                       user_id=watch.user_id, turn_index=watch.turn_index, link=link):
                recorded += 1
                logger.info("askfriend: a colleague replied (turn %s)", watch.turn_index)
        if mine:  # offered to share once their messages answer the question
            from .answers import offer_from_reply

            offer_from_reply(org_id, watch.conversation_id, watch.user_id, watch.turn_index, mine[0])
    return recorded
