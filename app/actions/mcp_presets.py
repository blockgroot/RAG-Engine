"""The five connectors' MCP servers, as presets an admin adds in one click.

Every preset is the vendor's own server. A preset knows what a bare URL cannot:

* **How people sign in.** Linear and Notion register Handbook dynamically;
  GitHub signs in through the GitHub App (``client``); Slack (a USER token) and
  Google (``drive.file`` + Docs + Sheets) through the company's own app
  (``auth/org_apps``), which neither vendor lets a client register for itself.
* **Which tools are reads** (``reads``), for servers that do not mark them.
  Which tools are ON is the admin's choice; reads and the everyday writes
  (``defaults``) start on, never a destructive one.
* **That the account is the company's**: ``account_check`` after sign-in, or
  ``target_check`` on each write's target (and what a write may carry: Google's
  Sheets server has no RAW switch, so a formula is refused there).
* **Which servers are one product** (``group``): Google's Drive, Docs and Sheets,
  one tile and one sign-in.

A server added by URL keeps the generic rules: every tool off, lookups only for
tools the server marks read-only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from ..core.exceptions import ActionRejected


@dataclass(frozen=True)
class Preset:
    key: str
    name: str
    url: str
    note: str = ""
    #: ``(org_id) -> (client_id, client_secret)`` for servers that cannot register
    #: Handbook: the company's own app (``org_apps``), else settings'.
    client: Callable[[str | None], tuple[str | None, str | None]] | None = None
    #: Sign-in endpoints and scope, when the server advertises none.
    oauth: dict | None = None
    reads: re.Pattern | None = None
    account_check: Callable[[str, str, str], bool] | None = None  # (org_id, email, token)
    target_check: Callable[[str, str, dict], None] | None = None  # (org_id, tool, args)
    #: Required fields ``target_check`` fills from the company's connections, offered
    #: to the model as optional so it drafts instead of asking.
    fills: tuple[str, ...] = ()
    extra_auth_params: dict = field(default_factory=dict)
    #: Which of the scopes a server advertises to ask for (least privilege);
    #: ``None`` asks for all of them.
    scopes: re.Pattern | None = None
    #: Servers of one product, added together and signed in to once.
    group: str | None = None
    #: The Handbook connector this server belongs to (``oauth_connections.provider``):
    #: in a space, its tools are offered only when that connector is connected there.
    source: str | None = None
    #: The everyday writes Agent mode does, on (each with its card) when the tools
    #: are first listed, beside every read; never a destructive one. The admin
    #: changes any of it after.
    defaults: re.Pattern | None = None

    def pick_scopes(self, offered: list[str]) -> list[str]:
        return [s for s in offered if self.scopes is None or self.scopes.search(s)]

    def is_read(self, tool: str) -> bool:
        return bool(self.reads and self.reads.search(tool))


# -- Linear ---------------------------------------------------------------------------


def _linear_account(org_id: str, email: str, token: str) -> bool:
    """The sign-in is to the Linear workspace the company connected (company-wide
    or in any space): ``get_workspace``'s id is the connection's workspace id."""
    from ..auth.credentials import connected_anywhere
    from .mcp_client import McpSession, result_json

    company = {ext for ext, _cfg in connected_anywhere(org_id, "linear") if ext}
    if not company:
        return False
    session = McpSession(LINEAR.url, token, timeout=30)
    session.open()
    return result_json(session.call_tool("get_workspace", {}, write=False)).get("id") in company


LINEAR = Preset(
    key="linear", name="Linear", url="https://mcp.linear.app/mcp", source="linear",
    reads=re.compile(r"^(get_|list_|search_)"),
    defaults=re.compile(r"^(save_issue|create_comment)$"),
    account_check=_linear_account,
)


# -- Notion ---------------------------------------------------------------------------

NOTION = Preset(
    key="notion", name="Notion", url="https://mcp.notion.com/mcp", source="notion",
    note="Each person picks which pages Notion shares when they sign in.",
    reads=re.compile(r"(search|fetch|get-|get_|list)", re.IGNORECASE),
    defaults=re.compile(r"^notion-(create-pages|update-page|create-comment)$"),
)


# -- GitHub ---------------------------------------------------------------------------


def _github_client(org_id: str | None = None) -> tuple[str | None, str | None]:
    from ..config.settings import GitHubSettings

    s = GitHubSettings.from_env()
    return s.client_id, s.client_secret


def _github_target(org_id: str, tool: str, args: dict) -> None:
    """A write's repository must be one of the company's own installations.

    A missing or wrong owner is set to the ONE installation holding that repo
    (``args["owner"]``); two candidates are refused, never picked."""
    from ..auth.credentials import connected_anywhere
    from ..core.exceptions import SourceError
    from ..githublive.repos import resolve_repo, scope_from_config

    owner, repo = str(args.get("owner") or ""), str(args.get("repo") or "")
    if not repo:
        return  # not aimed at a repository (e.g. a search); GitHub's own checks apply
    scopes = [scope_from_config(config) for _ext, config in connected_anywhere(org_id, "github")]
    named = set()
    for scope in scopes:
        if owner:
            try:
                resolve_repo(scope, f"{owner}/{repo}")
                return
            except SourceError:
                pass
        try:
            named.add(resolve_repo(scope, repo))
        except SourceError:
            continue
    if len(named) == 1:
        args["owner"] = next(iter(named)).split("/")[0]
        return
    raise ActionRejected(f"{owner + '/' if owner else ''}{repo} isn't a repository your company connected to Handbook."
                         + (f" It has several named {repo}: {', '.join(sorted(named))}. Say which." if named else ""))


GITHUB = Preset(
    key="github", name="GitHub", url="https://api.githubcopilot.com/mcp/", source="github",
    note="Signs in through Handbook's GitHub App, which can only write issues.",
    client=_github_client,
    # A GitHub App's sign-in ignores OAuth scopes; its permissions (Issues: write) apply.
    scopes=re.compile(r"^$"),
    reads=re.compile(r"^(issue_read|get_|list_|search_)"),
    defaults=re.compile(r"^(issue_write|add_issue_comment)$"),
    target_check=_github_target,
    fills=("owner",),
)


# -- Slack ----------------------------------------------------------------------------


def _slack_client(org_id: str | None = None) -> tuple[str | None, str | None]:
    from ..auth.org_apps import slack_settings

    s = slack_settings(org_id)
    return s.client_id, s.client_secret


def _slack_account(org_id: str, email: str, token: str) -> bool:
    """The sign-in is to the Slack workspace the company connected."""
    import httpx

    from ..auth.credentials import connected_anywhere

    company = {ext for ext, _cfg in connected_anywhere(org_id, "slack") if ext}
    try:
        team = httpx.post("https://slack.com/api/auth.test", timeout=15,
                          headers={"Authorization": f"Bearer {token}"}).json().get("team_id")
    except (httpx.HTTPError, ValueError):
        return False
    return bool(team) and team in company


#: Every scope Slack's MCP server supports (its oauth-protected-resource
#: ``scopes_supported``). Slack lists only the tools the granted scopes allow, so
#: all are asked for and the admin decides tool by tool, as for every server.
#: The Slack app's user scopes are this list (``connector_apps``), or the
#: sign-in is refused.
SLACK_SCOPES = (
    "canvases:read", "canvases:write", "channels:history", "channels:read",
    "channels:write", "chat:write", "emoji:read", "files:read", "files:write",
    "groups:history", "groups:read", "groups:write", "im:history", "im:read", "im:write",
    "lists:read", "lists:write", "mpim:history", "mpim:read", "mpim:write", "pins:read",
    "pins:write", "reactions:read", "reactions:write", "search:read.files",
    "search:read.im", "search:read.mpim", "search:read.private", "search:read.public",
    "search:read.users", "todos:read", "todos:write", "users:read", "users:read.email",
)

SLACK = Preset(
    key="slack", name="Slack", url="https://mcp.slack.com/mcp", source="slack",
    note="Turn on the MCP server in your Slack app (Agents) first. Posts as the person who approves it.",
    # Slack's server registers no clients; it admits an internal app, which a
    # company's own app (created in its workspace, not distributed) is.
    client=_slack_client,
    # Slack's user sign-in (a user token, never the bot's).
    oauth={"authorization_endpoint": "https://slack.com/oauth/v2_user/authorize",
           "token_endpoint": "https://slack.com/api/oauth.v2.user.access",
           "scope": " ".join(SLACK_SCOPES)},
    # Slack's reads are slack_search_* and slack_read_*; never ``get_``:
    # slack_get_file_upload_url is the first step of an upload.
    reads=re.compile(r"(^|_)(list|find|read|search)_"),
    defaults=re.compile(r"send_message$"),
    account_check=_slack_account,
)


# -- Google ---------------------------------------------------------------------------


def _google_client(org_id: str | None = None) -> tuple[str | None, str | None]:
    from ..auth.org_apps import google_settings

    s = google_settings(org_id)
    return s.client_id, s.client_secret


def _google_account(org_id: str, email: str, token: str) -> bool:
    """The Google account is the person's own work address."""
    import httpx

    try:
        info = httpx.get("https://openidconnect.googleapis.com/v1/userinfo", timeout=15,
                         headers={"Authorization": f"Bearer {token}"}).json()
    except (httpx.HTTPError, ValueError):
        return False
    return bool(info.get("email_verified")) and (info.get("email") or "").lower() == email.lower()


def _holds(value, key: str) -> bool:
    """Whether ``key`` appears at any depth of a JSON value."""
    if isinstance(value, dict):
        return key in value or any(_holds(v, key) for v in value.values())
    return isinstance(value, list) and any(_holds(v, key) for v in value)


def _google_target(org_id: str, tool: str, args: dict) -> None:
    """What Google's servers may be sent.

    Cells are plain values, never formulas: Google's Sheets server has no RAW
    switch, so its formula tool and a batch update carrying a ``formulaValue``
    are refused. A file is shared only with someone in the company (never a
    public link or a Chat space, whose members are unknown): company content
    never goes to an outside address, as an account must be the company's."""
    if tool == "update_formulas" or (tool == "update_spreadsheet" and _holds(args.get("requests"), "formulaValue")):
        raise ActionRejected("Handbook writes cells as plain values, never formulas.")
    if tool != "share_file":
        return
    if args.get("chatSpaceId") or args.get("permissionId"):
        raise ActionRejected("Handbook shares a file only with a person in your company.")
    person = str(args.get("emailAddress") or "").strip()
    if not person:
        return
    from ..auth.users import get_member_by_address

    if get_member_by_address(person, org_id) is None:
        raise ActionRejected(f"{person} isn't in your company on Handbook, so the file can't be shared with them.")


_GOOGLE_OAUTH = {
    "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
    "token_endpoint": "https://oauth2.googleapis.com/token",
    # drive.file: only files Handbook made or the person opened with it; every one
    # of Google's three servers accepts it. No restricted scope, so no yearly
    # security assessment. openid email: for ``_google_account``.
    "scope": "openid email https://www.googleapis.com/auth/drive.file "
             "https://www.googleapis.com/auth/documents https://www.googleapis.com/auth/spreadsheets",
}


def _google(key: str, name: str, host: str) -> Preset:
    """One of Google's servers; the three share a client, a scope and one sign-in."""
    return Preset(
        key=key, name=name, url=f"https://{host}.googleapis.com/mcp/v1", source="google",
        group="google_workspace", client=_google_client, oauth=_GOOGLE_OAUTH,
        extra_auth_params={"access_type": "offline", "prompt": "consent"},
        account_check=_google_account, target_check=_google_target,
        defaults=re.compile(r"^(create_file|update_doc|update_values|append_values)$"),
    )


# Google's servers mark their own read-only tools, so no ``reads`` pattern.
GOOGLE_DRIVE = _google("google_drive", "Google Drive", "drivemcp")
GOOGLE_DOCS = _google("google_docs", "Google Docs", "docsmcp")
GOOGLE_SHEETS = _google("google_sheets", "Google Sheets", "sheetsmcp")

PRESETS: dict[str, Preset] = {p.key: p for p in (LINEAR, NOTION, GITHUB, SLACK,
                                                 GOOGLE_DRIVE, GOOGLE_DOCS, GOOGLE_SHEETS)}


#: How a group is shown and added: one tile, one sign-in.
GROUPS: dict[str, dict] = {
    "google_workspace": {
        "name": "Google Workspace",
        "note": "Docs, Sheets and Drive. Enable the Drive, Docs and Sheets MCP APIs in your "
                "Google Cloud project first. Handbook reaches only files it made or that you opened with it.",
    },
}


def in_group(group: str) -> list[Preset]:
    return [p for p in PRESETS.values() if p.group == group]


def preset_for(url: str) -> Preset | None:
    """The preset a server was added from, by its address."""
    clean = (url or "").rstrip("/")
    return next((p for p in PRESETS.values() if p.url.rstrip("/") == clean), None)
