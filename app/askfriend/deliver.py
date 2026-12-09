"""Getting the note to the colleague: a Slack DM posted AS THE ASKER (their own
sign-in, ``slack_link``), or an email from Handbook whose Reply-To is the asker.
Either way the colleague answers the asker directly. A Slack DM's reply is noticed
(``replies.py``); an email's is not.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from ..auth.credentials import get_live_connection_token
from ..auth.email import EmailOutcomeUnknown, _dispatch
from ..core.exceptions import ProviderError
from ..sources.slack_utils import lookup_user_id, open_dm, post_message_outcome, tagged_message_ts

logger = logging.getLogger(__name__)


class DeliveryError(ProviderError):
    """The note did not reach the colleague; nothing was recorded, so the asker can retry."""


class DeliveryUnknown(ProviderError):
    """It went out and no answer came back: it may have arrived. Never retried
    automatically (a retry could send it twice); the asker is told and decides."""


#: Tags our DM so a post whose answer never came back can be looked up.
_SLACK_EVENT = "handbook_ask_friend"


@dataclass(frozen=True)
class SlackSent:
    """Where the note landed: the reply is watched for in this DM, after ``ts``.
    ``ts`` is None when a timed-out post was found but Slack named no time."""

    channel: str
    ts: str | None
    recipient: str


def company_slack(org_id: str, workspace_id: str | None) -> bool:
    """Whether this chat's scope (the space, else the company) has Slack connected:
    only then can the asker sign in to it and reach a colleague there."""
    scopes = [workspace_id, None] if workspace_id else [None]
    for scope in scopes:
        try:
            get_live_connection_token(org_id, "slack", workspace_id=scope)
            return True
        except ProviderError:
            continue
    return False


def slack_text(note: str, question: str) -> str:
    """What the colleague reads in a DM from the asker."""
    return (
        f"{note}\n\n*Question:* {question}\n\n"
        "_Sent with Handbook's Ask a friend: Handbook couldn't find this in our documents._"
    )


def email_text(asker_name: str, note: str, question: str, link: str | None = None) -> str:
    answer = (f"Answer in Handbook (you can also share it with everyone): {link}\n\n"
              f"Or reply to this email to answer {asker_name} only." if link
              else f"Just reply to this email to answer {asker_name}.")
    return (
        f"{asker_name} asked Handbook something it couldn't answer and thought you might know.\n\n"
        f"{note}\n\nQuestion: {question}\n\n{answer}"
    )


def email_html(asker_name: str, note: str, question: str, link: str) -> str:
    """The same email with an "Answer in Handbook" button (the sign-in email's look)."""
    from ..auth.email import _link_email

    return _link_email(
        title=f"{asker_name} asked you a question",
        lead=f"{note}\n\nQuestion: {question}",
        button="Answer in Handbook",
        link=link,
        note=(f"Answering in Handbook reaches {asker_name} at once, and you can choose to share "
              f"it with everyone. Or just reply to this email to answer {asker_name} only."),
    )


def send_slack(token: str, recipient_email: str, text: str, *, key: str) -> SlackSent:
    """DM the colleague with the asker's own token. ``DeliveryError``: it did not
    arrive (retry is safe); ``DeliveryUnknown``: it may have. ``key`` names this ask:
    the DM carries it, so a timed-out post is looked up before anyone decides."""
    recipient = lookup_user_id(token, recipient_email)
    if not recipient:
        raise DeliveryError("The colleague is not in this Slack")
    channel = open_dm(token, recipient)
    if not channel:
        raise DeliveryError("Could not open a Slack DM")
    outcome, ts = post_message_outcome(
        token, channel, text, metadata={"event_type": _SLACK_EVENT, "event_payload": {"key": key}}
    )
    if outcome == "sent":
        return SlackSent(channel, ts, recipient)
    if outcome == "rejected":
        raise DeliveryError("Slack did not accept the message")
    landed = tagged_message_ts(token, channel, _SLACK_EVENT, key)
    if landed:
        return SlackSent(channel, landed if isinstance(landed, str) else None, recipient)
    if landed is False:
        raise DeliveryError("Slack did not keep the message")
    raise DeliveryUnknown("Slack did not answer; the message may have arrived")


def send_email(recipient_email: str, asker_email: str, asker_name: str, text: str,
               html_body: str | None = None) -> None:
    """Email the colleague with Reply-To = the asker. Raises ``DeliveryError``, or
    ``DeliveryUnknown`` when it may have gone out."""
    try:
        _dispatch(
            recipient_email,
            f"{asker_name} asked you a question via Handbook",
            text,
            None,
            html_body=html_body,
            reply_to=asker_email,
        )
    except EmailOutcomeUnknown as exc:
        raise DeliveryUnknown("The email may have been sent", cause=exc) from exc
    except ProviderError as exc:
        raise DeliveryError("The email was not sent", cause=exc) from exc
