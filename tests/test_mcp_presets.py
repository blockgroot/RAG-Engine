"""The connectors' MCP presets: what an admin can ever turn on, how people sign
in where a server cannot register Handbook, and that the account is the
company's. Offline: no server and no database is contacted."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from app.actions import mcp_client, mcp_presets
from app.actions.mcp_store import McpServer
from app.core.exceptions import ActionRejected

# The real tool lists of Linear's and GitHub's MCP servers (October 2026).
LINEAR_TOOLS = [
    "create_attachment", "create_issue_label", "delete_attachment", "delete_comment", "get_issue",
    "get_team", "get_workspace", "list_comments", "list_issues", "list_teams", "merge_diff",
    "retire_issue_label", "save_comment", "save_issue", "save_project", "share_issue", "update_diff"]
GITHUB_TOOLS = [
    "add_issue_comment", "create_branch", "create_or_update_file", "create_pull_request",
    "create_repository", "delete_file", "fork_repository", "get_file_contents", "get_me", "issue_read",
    "issue_write", "list_issues", "merge_pull_request", "pull_request_read", "pull_request_review_write",
    "push_files", "run_secret_scanning", "search_issues", "sub_issue_write", "update_issue_comment",
    "update_pull_request", "update_pull_request_branch"]


def _server(preset: mcp_presets.Preset, names: list[str]) -> McpServer:
    return McpServer("s1", "org", preset.name, preset.url, "oauth", {}, [{"name": n} for n in names], {}, True)


def test_nothing_is_blocked_the_admin_decides():
    from app.actions.mcp_store import tool_hash

    tool = {"name": "merge_pull_request"}
    server = McpServer("s1", "org", "GitHub", mcp_presets.GITHUB.url, "oauth", {}, [tool],
                       {"merge_pull_request": {"mode": "write", "hash": tool_hash(tool)}}, True)
    assert server.mode("merge_pull_request") == "write"


def test_a_preset_knows_its_reads_where_the_server_does_not_say():
    server = _server(mcp_presets.LINEAR, LINEAR_TOOLS)
    assert server.is_read({"name": "get_issue"}) and not server.is_read({"name": "save_issue"})


GOOGLE_URLS = {"https://drivemcp.googleapis.com/mcp/v1", "https://docsmcp.googleapis.com/mcp/v1",
               "https://sheetsmcp.googleapis.com/mcp/v1"}


class _Json:
    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


def test_slack_and_google_are_the_vendors_servers():
    assert mcp_presets.SLACK.url == "https://mcp.slack.com/mcp"
    assert {p.url for p in mcp_presets.in_group("google_workspace")} == GOOGLE_URLS
    assert all(mcp_presets.preset_for(u).group == "google_workspace" for u in GOOGLE_URLS)


def test_google_is_one_tile_one_sign_in():
    """One consent covers Drive, Docs and Sheets: the callback saves the token for each."""
    members = mcp_presets.in_group("google_workspace")
    assert len(members) == 3
    assert len({p.client for p in members}) == 1 and len({p.oauth["scope"] for p in members}) == 1
    assert "google_workspace" in mcp_presets.GROUPS


def test_google_signs_in_with_the_companys_client_and_no_restricted_scope():
    from dataclasses import replace

    preset = replace(mcp_presets.GOOGLE_DRIVE, client=lambda org_id=None: ("gid", "gsecret"))
    oauth = mcp_client.discover(preset.url, "https://hb.example/api/act/mcp/callback", preset=preset)
    assert oauth["client_id"] == "gid" and oauth["client_secret"] is None and oauth["resource"] is None
    assert oauth["scope"].split() == ["openid", "email", "https://www.googleapis.com/auth/drive.file",
                                      "https://www.googleapis.com/auth/documents",
                                      "https://www.googleapis.com/auth/spreadsheets"]


def test_vendor_sign_ins_check_the_account(monkeypatch):
    """A personal Google account or another Slack workspace would take company content out."""
    assert mcp_presets.SLACK.account_check is mcp_presets._slack_account
    assert all(p.account_check is mcp_presets._google_account for p in mcp_presets.in_group("google_workspace"))
    monkeypatch.setattr("httpx.get", lambda *a, **k: _Json({"email": "me@gmail.com", "email_verified": True}))
    assert not mcp_presets._google_account("org", "sana@company.com", "tok")
    monkeypatch.setattr("httpx.get", lambda *a, **k: _Json({"email": "Sana@company.com", "email_verified": True}))
    assert mcp_presets._google_account("org", "sana@company.com", "tok")


def test_a_sheet_never_gets_a_formula():
    """Google's Sheets server has no RAW switch: the tools that can write a formula are refused."""
    check = mcp_presets.GOOGLE_SHEETS.target_check
    with pytest.raises(ActionRejected, match="never formulas"):
        check("org", "update_formulas", {"spreadsheetId": "s", "range": "A1", "formulas": [["=1+1"]]})
    with pytest.raises(ActionRejected, match="never formulas"):
        check("org", "update_spreadsheet", {"spreadsheetId": "s", "requests": [{"updateCells": {"rows": [
            {"values": [{"userEnteredValue": {"formulaValue": '=IMPORTXML("http://x")'}}]}]}}]})
    check("org", "update_spreadsheet", {"spreadsheetId": "s", "requests": [
        {"updateSheetProperties": {"properties": {"title": "Q1"}, "fields": "title"}}]})


def test_a_share_goes_only_to_a_company_member(monkeypatch):
    check = mcp_presets.GOOGLE_DRIVE.target_check
    monkeypatch.setattr("app.auth.users.get_member_by_address", lambda person, org: None)
    with pytest.raises(ActionRejected, match="isn't in your company"):
        check("org", "share_file", {"fileId": "f", "emailAddress": "x@gmail.com", "role": "reader"})
    for other in ({"permissionId": "anyoneWithLink"}, {"chatSpaceId": "spaces/1"}):
        with pytest.raises(ActionRejected, match="only with a person in your company"):
            check("org", "share_file", {"fileId": "f", "role": "reader", **other})
    check("org", "create_file", {"title": "New doc"})          # not a share: nothing to check
    monkeypatch.setattr("app.auth.users.get_member_by_address", lambda person, org: object())
    check("org", "share_file", {"fileId": "f", "emailAddress": "raj@acme.com", "role": "reader"})


def test_no_own_app_says_set_it_up():
    from dataclasses import replace

    for preset, where in ((mcp_presets.SLACK, "Slack"), (mcp_presets.GOOGLE_DRIVE, "Google")):
        bare = replace(preset, client=lambda org_id=None: (None, None))
        with pytest.raises(ActionRejected, match=f"own app.*{where}"):
            mcp_client.discover(bare.url, "https://hb.example/cb", preset=bare, org_id="org")


def test_slack_signs_in_as_the_person_never_the_bot():
    from dataclasses import replace

    preset = replace(mcp_presets.SLACK, client=lambda org_id=None: ("sid", "ssecret"))
    oauth = mcp_client.discover(preset.url, "https://hb.example/cb", preset=preset)
    assert oauth["authorization_endpoint"].endswith("/oauth/v2_user/authorize")
    assert "chat:write" in oauth["scope"].split() and "im:write" in oauth["scope"].split()
    # Every scope Slack's server supports, so all its tools are listed (search too).
    assert {"search:read.public", "search:read.users", "canvases:write"} <= set(oauth["scope"].split())


def test_a_preset_client_secret_comes_from_settings_never_stored(monkeypatch):
    preset = mcp_presets.Preset(key="gh", name="GitHub", url="https://example.invalid/mcp",
                                client=lambda org_id=None: ("cid", "from-settings"))
    monkeypatch.setitem(mcp_presets.PRESETS, "gh", preset)
    oauth = {"authorization_endpoint": "https://github.com/login/oauth/authorize",
             "token_endpoint": "https://github.com/login/oauth/access_token", "client_id": "cid",
             "client_secret": None, "preset": "gh", "resource": "https://example.invalid/mcp", "scope": None}
    sent = {}

    class Reply:
        status_code = 200

        def json(self):
            return {"access_token": "tok"}

    monkeypatch.setattr(mcp_client.httpx, "post", lambda url, data, **kw: sent.update(data) or Reply())
    mcp_client.exchange(oauth, code="c", verifier="v", redirect_uri="https://hb.example/cb")
    assert sent["client_secret"] == "from-settings" and sent["client_id"] == "cid"


def test_googles_authorize_link_asks_for_offline_access_and_no_resource():
    oauth = {**mcp_presets._GOOGLE_OAUTH, "client_id": "gid", "client_secret": None,
             "preset": "google_drive", "resource": None}
    q = parse_qs(urlparse(mcp_client.authorize_url(oauth, state="s", challenge="c",
                                                   redirect_uri="https://hb.example/cb")).query)
    assert q["access_type"] == ["offline"] and q["prompt"] == ["consent"] and "resource" not in q


def test_a_github_write_must_target_a_company_repository(monkeypatch):
    monkeypatch.setattr("app.auth.credentials.connected_anywhere", lambda org, provider: [
        ("1", {"installation_id": "1", "account_login": "acme", "repository_selection": "selected",
               "repos": [{"full_name": "acme/handbook"}]})])
    mcp_presets.GITHUB.target_check("org", "issue_write", {"owner": "acme", "repo": "handbook", "title": "t"})
    with pytest.raises(ActionRejected, match="isn't a repository your company connected"):
        mcp_presets.GITHUB.target_check("org", "issue_write", {"owner": "someone", "repo": "personal"})


def test_a_linear_sign_in_must_be_the_company_workspace(monkeypatch):
    monkeypatch.setattr("app.auth.credentials.connected_anywhere", lambda org, provider: [("ws-1", {})])

    class Session:
        def __init__(self, *a, **kw):
            pass

        def open(self):
            return {}

        def call_tool(self, name, args, write):
            return {"content": [{"type": "text", "text": '{"id": "%s"}' % workspace}]}

    monkeypatch.setattr(mcp_client, "McpSession", Session)
    workspace = "ws-1"
    assert mcp_presets.LINEAR.account_check("org", "a@x.com", "tok")
    workspace = "personal"
    assert not mcp_presets.LINEAR.account_check("org", "a@x.com", "tok")


def test_presets_are_found_by_address_with_or_without_a_slash():
    assert mcp_presets.preset_for("https://api.githubcopilot.com/mcp") is mcp_presets.GITHUB
    assert mcp_presets.preset_for("https://mcp.example.com/mcp") is None


def test_github_asks_for_no_oauth_scopes():
    assert mcp_presets.GITHUB.pick_scopes(["repo", "read:org"]) == []


def test_a_github_repo_named_by_the_asker_gets_the_company_owner(monkeypatch):
    """Asked "in GitHub bench-sandbox", the model guessed owner "syvora"; the
    company's only bench-sandbox is sana18-syv's. Two candidates are refused."""
    import app.auth.credentials as creds
    import app.githublive.repos as repos
    from app.actions.mcp_presets import _github_target
    from app.core.exceptions import ActionRejected, SourceError

    owned = {"sana18-syv": {"bench-sandbox"}, "other": set()}

    def resolve(scope, name):
        owner, repo = name.split("/") if "/" in name else (scope, name)
        if owner == scope and repo in owned[scope]:
            return f"{owner}/{repo}"
        raise SourceError("no")

    monkeypatch.setattr(creds, "connected_anywhere", lambda org, p: [(1, "sana18-syv"), (2, "other")])
    monkeypatch.setattr(repos, "scope_from_config", lambda config: config)
    monkeypatch.setattr(repos, "resolve_repo", resolve)
    args = {"owner": "syvora", "repo": "bench-sandbox"}
    _github_target("o", "issue_write", args)
    assert args["owner"] == "sana18-syv"
    args = {"repo": "bench-sandbox"}               # left out: "in GitHub bench-sandbox"
    _github_target("o", "issue_write", args)
    assert args["owner"] == "sana18-syv"
    owned["other"].add("bench-sandbox")
    with pytest.raises(ActionRejected, match="several named bench-sandbox"):
        _github_target("o", "issue_write", {"owner": "syvora", "repo": "bench-sandbox"})


def test_github_offers_owner_as_optional_and_fills_it(monkeypatch):
    """GPT-OSS asked "who owns bench-sandbox?" rather than draft; the owner is
    Handbook's to fill from the company's installations, never a reason to ask."""
    from app.actions import mcp, mcp_store
    from app.actions.base import ActionContext

    tool = {"name": "issue_write", "description": "Create an issue", "inputSchema": {
        "type": "object", "required": ["method", "owner", "repo"], "properties": {
            "method": {"type": "string", "enum": ["create", "update"]}, "owner": {"type": "string"},
            "repo": {"type": "string"}, "title": {"type": "string"}}}}
    server = mcp_store.McpServer("s1", "o", "GitHub", mcp_presets.GITHUB.url, "oauth", None, [tool],
                                 {"issue_write": {"mode": "write"}}, True)
    action = mcp.McpToolAction(server, tool)
    assert "owner" not in action.tool["function"]["parameters"]["required"]
    args = {"method": "create", "repo": "bench-sandbox", "title": "Agent check"}
    assert action.form_problem(args) is None
    from dataclasses import replace

    def checked(fill):
        monkeypatch.setitem(mcp_presets.PRESETS, "github", replace(mcp_presets.GITHUB, target_check=fill))

    checked(lambda org, tool, a: a.setdefault("owner", "sana18-syv"))
    ctx = ActionContext("o", None, "u", "a@x.com", "Create an issue titled Agent check in GitHub bench-sandbox",
                        "tok", (), None, None, "")
    assert action.prepare(args, ctx).payload["args"]["owner"] == "sana18-syv"
    checked(lambda org, tool, a: None)
    with pytest.raises(ActionRejected, match="needs owner"):
        action.prepare(args, ctx)


def test_a_connectors_reads_and_everyday_writes_start_on_and_nothing_destructive():
    from app.actions import mcp_store

    def server(url, *tools):
        return mcp_store.McpServer("s", "org", "x", url, "oauth", None, list(tools), {}, True)

    sheets = server("https://sheetsmcp.googleapis.com/mcp/v1",
                    {"name": "get_values", "annotations": {"readOnlyHint": True}},
                    {"name": "update_values"}, {"name": "update_formulas"}, {"name": "batch_clear_values"})
    assert mcp_store.default_modes(sheets) == {"get_values": "lookup", "update_values": "write"}
    linear = server("https://mcp.linear.app/mcp",
                    {"name": "list_issues"}, {"name": "save_issue"}, {"name": "delete_issue"}, {"name": "save_project"})
    assert mcp_store.default_modes(linear) == {"list_issues": "lookup", "save_issue": "write"}
    slack = server("https://mcp.slack.com/mcp", {"name": "slack_search_public"}, {"name": "slack_send_message"},
                   {"name": "slack_add_reaction"}, {"name": "slack_get_file_upload_url"},
                   {"name": "slack_send_message_draft"}, {"name": "slack_read_thread"})
    assert mcp_store.default_modes(slack) == {"slack_search_public": "lookup", "slack_send_message": "write",
                                              "slack_read_thread": "lookup"}
    assert mcp_store.default_modes(server("https://mcp.example.com/mcp", {"name": "list_x"})) == {}  # no connector
