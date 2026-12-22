# Slack and Google through their own MCP servers: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status (2026-12-14):**
- Task 0: Google done; the Slack sign-in is still open.
- Tasks 1-2: done (`c431b36`, `bb97639`).
- Task 3: docs done; the live staging run is still open.
- Follow-up: the bench's Slack and Google scenario checks still name the old tool names (`create_sheet`, `rows`) and need new baselines.

**Goal:** In Agent mode, use Slack's and Google's own hosted MCP servers, and delete Handbook's own servers for them (`app/mcphost`).

**Architecture:** The `SLACK` preset in `app/actions/mcp_presets.py` points at `https://mcp.slack.com/mcp`. `GOOGLE_WORKSPACE` becomes three presets, Google's Drive, Docs and Sheets servers, in one group: one tile, one sign-in, using the `GROUPS` mechanism that exists but is unused. Both sign in through the company's own app (`org_apps`), which every company registers as its first setup step. The guarantees that lived in `app/mcphost` move into the presets' `account_check` and `target_check`, which run on our side for every server: the account is the company's, Sheets cells are written RAW, and files are shared only inside the company. Then `app/mcphost`, its router, its address setting and the migration code for retired addresses are deleted.

**Tech Stack:** Python 3, FastAPI, httpx, pytest. Next.js admin panels (two key maps only).

**Spec:** No separate spec. Decided in conversation on 2026-12-14:
- Slack's hosted server admits internal apps. An app a company creates in its own workspace, without public distribution, is internal. It needs no dynamic client registration; it uses the app's client id and Slack's user-token endpoints.
- Google's Workspace MCP servers became generally available on 2026-11-24, one endpoint per product, with that product's MCP API enabled in the company's Cloud project.
- No fallback. Registering its own Slack and Google app is every company's first setup step.
- Handbook has no customers yet: no migration for existing companies or servers.
- Ask, Chart and the other read modes are unchanged. They read from the index.
- Work on the new branch `feat/vendor-mcp-slack-google` from `main`, in the worktree `.claude/worktrees/feat+vendor-mcp-slack-google`.

## Global Constraints

- Only Agent mode changes. Ask, Chart, sync and the Slack bot import nothing from `app/actions/`.
- Every tool starts off, and the admin decides each one. A tool whose schema changed is off again (the existing hash).
- Each person signs in with their own account (`user_connections`, provider `mcp:<id>`). Never a shared or admin key for writes.
- The account must be the company's: `account_check` after sign-in (Slack: the connected team; Google: the person's own verified email).
- Slack posts with the person's USER token, never the bot's.
- Google writes cells RAW, never as formulas.
- A Google file is shared only with a member of the company (`get_member_by_address`).
- Run only the files this plan touches: `pytest tests/test_mcp_presets.py tests/test_mcp_actions.py -v`. Never the full suite (memory: it stalls on the remote DB and the LLM quota).
- Live tests go to the staging Slack workspace's `#hb-testing` only, as the test account in memory (`test-account-email.md`).
- Commit each task on `feat/vendor-mcp-slack-google`. Never push until the user says so (memory: `push-only-when-told.md`).

## Review Focus

1. **Sign-in to a personal Google account or another Slack workspace** is refused, as today. Pinned in Task 1.
2. **A Sheets value that starts with `=`** reaches Google as text, never as a formula. Pinned in Task 1.
3. **A company that has not set up its own Slack or Google app yet** gets "set up your company's own app under Sources" when adding or signing in, never a raw OAuth error. Pinned in Task 1.
4. **One Google sign-in** saves the token for all three Google servers, so a person never signs in three times. Pinned in Task 1 (the callback's existing group loop, now used).
5. **Nothing still imports `app.mcphost` or reads `mcp_host_url`** after the delete. A stale import would break app start-up. Pinned in Task 2 (an import check of `app.api.main` and a grep).

---

### Task 0: Check the vendor servers before writing code (no code; needs the user)

This decides the values Task 1 copies in. If a check fails, stop and report: the plan depends on these servers working with a company's own app.

**Files:**
- Modify: this plan, its **Findings** section at the end

- [ ] **Step 1: Slack** (the user, in the staging Slack app's settings): **Agents** → turn the Slack MCP server on. Then sign in with an MCP client through `https://slack.com/oauth/v2_user/authorize` and list the tools at `https://mcp.slack.com/mcp`. Record:
  - the user scopes it asks for
  - every tool name, and its `readOnlyHint` / `destructiveHint`
  - whether `auth.test` accepts the token (`_slack_account` relies on it)
  - the post tool, and how it takes a channel: name or id
- [ ] **Step 2: Google** (the user, in the staging Cloud project): enable the Drive, Docs and Sheets MCP APIs. Confirm the endpoints, which are expected to be:
  - `https://drivemcp.googleapis.com/mcp/v1`
  - `https://docsmcp.googleapis.com/mcp/v1`
  - `https://sheetsmcp.googleapis.com/mcp/v1`

  Record:
  - the scopes each needs, and whether `drive.file` is enough
  - whether the servers advertise OAuth metadata
  - tool names and read-only hints
  - the share tool's recipient argument
  - every Sheets write tool's value-input argument and its default
- [ ] **Step 3: Write the findings** into **Findings** below.
- [ ] **Step 4: Gate.** Continue only if:
  - (a) both servers accept the staging app,
  - (b) Slack's token passes `auth.test`,
  - (c) every Sheets write tool takes a value-input argument or writes RAW by default.

  If (c) fails for a tool, Task 1 refuses that tool by name.

---

### Task 1: Point the presets at Slack's and Google's servers

**Files:**
- Modify: `app/actions/mcp_presets.py`
  - module docstring (lines 1-18)
  - `SLACK` (lines 183-194)
  - replace `GOOGLE_WORKSPACE` (lines 231-248) with `GOOGLE_DRIVE`, `GOOGLE_DOCS`, `GOOGLE_SHEETS`
  - `PRESETS`, `GROUPS`
  - delete `_hosted`
  - extend `_google_target`
- Modify: `app/actions/mcp_client.py`, `_no_app` (line 307)
- Modify: `frontend/components/admin/McpServersAdmin.tsx:24` and `frontend/components/admin/SpaceActPanel.tsx:22`. Only if the group key changes; the plan keeps it as `google_workspace`, so leave them.
- Test: `tests/test_mcp_presets.py`

**Interfaces:**
- Consumes: `_slack_client`, `_google_client`, `_slack_account`, `_google_account`, `_google_target` (this file); the Findings values. Below, `RECIPIENT_ARG` and `VALUE_INPUT_ARG` stand for the real argument names.
- Produces:
  - `SLACK: Preset`: key `"slack"`, url `"https://mcp.slack.com/mcp"`, `source="slack"`, `client=_slack_client`, `oauth` = Slack's user endpoints plus the Findings scopes, `account_check=_slack_account`.
  - `GOOGLE_DRIVE`, `GOOGLE_DOCS`, `GOOGLE_SHEETS: Preset`: keys `"google_drive"`, `"google_docs"`, `"google_sheets"`, `group="google_workspace"`, `source="google"`, `client=_google_client`, `oauth` scope = `"openid email "` + the Findings scopes, `extra_auth_params={"access_type": "offline", "prompt": "consent"}`, `account_check=_google_account`, `target_check=_google_target`, `fills=(VALUE_INPUT_ARG,)`.
  - `GROUPS["google_workspace"] = {"name": "Google Workspace", "note": "Enable the Drive, Docs and Sheets MCP APIs in your Google Cloud project first."}`
  - **`target_check` takes the tool name:** `Callable[[str, str, dict], None]`, called as `(org_id, tool, args)`. Change the call at `app/actions/mcp.py:289` to pass `self.mcp_tool["name"]`, and give `_github_target` the extra `tool` parameter (unused).
  - `_google_target(org_id: str, tool: str, args: dict) -> None`, used by all three Google presets. It raises `ActionRejected` for:
    - `update_formulas`, always: "Handbook writes cells as plain values, never formulas."
    - `update_spreadsheet` whose `requests` hold a `formulaValue` key at any depth: same message.
    - `share_file` with `chatSpaceId` or `permissionId`: "Handbook shares a file only with a person in your company."
    - `share_file` whose `emailAddress` is not a company member: the existing "isn't in your company" message.
    - Only if Task 3's live check finds that `update_values` / `append_values` store `=1+1` as a formula: a cell string starting with `=` in those two tools.
  - No `fills` on the Google presets: there is no value-input argument to fill.
  - `_no_app(preset)` keys on `preset.source in ("slack", "google")`, not on preset keys.

- [ ] **Step 1: Write the failing tests.** These replace `test_slack_and_google_are_handbooks_own_servers`, and `test_google_signs_in_with_handbooks_client_and_no_restricted_scope` gets its new scope list. The other Slack and Google tests are updated to the new preset names.

```python
def test_slack_and_google_are_the_vendors_servers():
    assert mcp_presets.SLACK.url == "https://mcp.slack.com/mcp"
    assert {p.url for p in mcp_presets.in_group("google_workspace")} == {
        "https://drivemcp.googleapis.com/mcp/v1", "https://docsmcp.googleapis.com/mcp/v1",
        "https://sheetsmcp.googleapis.com/mcp/v1"}          # or the Findings URLs


def test_google_is_one_tile_one_sign_in():
    members = mcp_presets.in_group("google_workspace")
    assert len(members) == 3 and len({p.client for p in members}) == 1
    assert len({p.oauth["scope"] for p in members}) == 1      # one consent covers all three


def test_slack_signs_in_as_the_person_never_the_bot():
    oauth = mcp_presets.SLACK.oauth
    assert oauth["authorization_endpoint"] == "https://slack.com/oauth/v2_user/authorize"
    assert oauth["token_endpoint"] == "https://slack.com/api/oauth.v2.user.access"


def test_vendor_sign_ins_check_the_account(monkeypatch):
    # Review focus 1
    assert mcp_presets.SLACK.account_check is mcp_presets._slack_account
    assert all(p.account_check is mcp_presets._google_account for p in mcp_presets.in_group("google_workspace"))
    monkeypatch.setattr("httpx.get", lambda *a, **k: _Json({"email": "me@gmail.com", "email_verified": True}))
    assert not mcp_presets._google_account("org", "sana@company.com", "tok")


def test_a_sheet_never_gets_a_formula():
    # Review focus 2
    check = mcp_presets.GOOGLE_SHEETS.target_check
    with pytest.raises(ActionRejected, match="never formulas"):
        check("org", "update_formulas", {"spreadsheetId": "s", "range": "A1", "formulas": [["=1+1"]]})
    with pytest.raises(ActionRejected, match="never formulas"):
        check("org", "update_spreadsheet", {"spreadsheetId": "s", "requests": [{"updateCells": {"rows": [
            {"values": [{"userEnteredValue": {"formulaValue": "=IMPORTXML(\"http://x\")"}}]}]}}]})
    check("org", "update_spreadsheet", {"spreadsheetId": "s", "requests": [
        {"updateSheetProperties": {"properties": {"title": "Q1"}, "fields": "title"}}]})   # no formula: passes


def test_a_share_goes_only_to_a_company_member(monkeypatch):
    check = mcp_presets.GOOGLE_DRIVE.target_check
    monkeypatch.setattr("app.auth.users.get_member_by_address", lambda person, org: None)
    with pytest.raises(ActionRejected, match="isn't in your company"):
        check("org", "share_file", {"fileId": "f", "emailAddress": "x@gmail.com", "role": "reader"})
    for other in ({"permissionId": "anyoneWithLink"}, {"chatSpaceId": "spaces/1"}):
        with pytest.raises(ActionRejected, match="only with a person in your company"):
            check("org", "share_file", {"fileId": "f", "role": "reader", **other})
    check("org", "create_file", {"title": "New doc"})          # not a share: nothing to check


def test_no_own_app_says_set_it_up():
    # Review focus 3
    from dataclasses import replace
    for preset, where in ((mcp_presets.SLACK, "Slack"), (mcp_presets.GOOGLE_DRIVE, "Google")):
        bare = replace(preset, client=lambda org_id=None: (None, None))
        with pytest.raises(ActionRejected, match=f"own app.*{where}"):
            mcp_client.discover(bare.url, "https://hb.example/cb", preset=bare, org_id="org")
```

Use the file's `_Json` helper if one exists, else add a 3-line class with `.json()`.

- [ ] **Step 2: Run the tests to check they fail**

Run: `pytest tests/test_mcp_presets.py -v`
Expected: FAIL with `AttributeError: ... has no attribute 'GOOGLE_SHEETS'`

- [ ] **Step 3: Implement** the presets, `GROUPS`, `_google_target` and `_no_app` as listed under Interfaces.
  - Google's servers mark their own reads, so no `reads` pattern. Slack's `reads` waits for its tool list.
  - Update the GitHub tests that call `target_check` directly to the new `(org_id, tool, args)` form.
  - The docstring says: "Slack's and Google's hosted servers, signed in through the company's own app."

- [ ] **Step 4: Run the tests to check they pass**

Run: `pytest tests/test_mcp_presets.py -v`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add app/actions/mcp_presets.py app/actions/mcp_client.py tests/test_mcp_presets.py
git commit -m "Agent mode: Slack and Google through their own MCP servers"
```

---

### Task 2: Delete Handbook's own Slack and Google servers

**Files:**
- Delete: `app/mcphost/` (`__init__.py`, `base.py`, `factory.py`, `slack.py`, `google.py`), `app/api/mcp_host.py`, `tests/test_mcp_host.py`
- Modify: `app/api/main.py` (lines 31 and 260: the `mcp_host_router` import and `include_router`)
- Modify: `app/config/server.py:183-199`: remove `mcp_host_url` and its `HANDBOOK_MCP_URL` read
- Modify: `app/actions/mcp_client.py:45-53`: `public_https` drops the "own servers may be local" exception and its docstring line
- Modify: `app/actions/mcp_presets.py`: delete `RETIRED`
- Modify: `app/actions/mcp_store.py:119-171`: `list_servers` drops the `RETIRED` check; delete `_move_retired` (and imports used only by it)
- Modify: `tests/test_mcp_actions.py:~435-450`: delete the retired-address migration test
- Modify: `deploy/selfhost/docker-compose.yml:26`: remove `HANDBOOK_MCP_URL`
- Modify: `evaluation/agent_scenarios.py:340-365`: Slack and Google tools are loaded live with the existing `load(...)` helper, like Linear, from `BENCH["BENCH_SLACK_MCP_TOKEN"]` and `BENCH["BENCH_GOOGLE_MCP_TOKEN"]`, each skipped when its token is unset. Drop the `object.__setattr__(GOOGLE_WORKSPACE, ...)` line, or point it at the three Google presets.

**Interfaces:**
- Consumes: Task 1's presets.
- Produces: no `app.mcphost`, no `mcp_host_url`, no `RETIRED`.

- [ ] **Step 1: Delete and edit** the files above.
- [ ] **Step 2: Check nothing still refers to them** (Review focus 5)

Run:
```bash
grep -rn "mcphost\|mcp_host\|RETIRED\|_move_retired\|HANDBOOK_MCP_URL\|GOOGLE_WORKSPACE" app tests evaluation deploy frontend --include=*.py --include=*.ts --include=*.tsx --include=*.yml
python -c "import app.api.main"
```
Expected: grep prints nothing; the import exits 0.

- [ ] **Step 3: Run the tests**

Run: `pytest tests/test_mcp_presets.py tests/test_mcp_actions.py -v`
Expected: all PASS

- [ ] **Step 4: Commit**

```bash
git add -A app tests evaluation deploy
git commit -m "Agent mode: delete Handbook's own Slack and Google MCP servers"
```

---

### Task 3: Docs, then a live run on staging

**Files:**
- Modify: `CLAUDE.md`, Act paragraph. Replace from "Slack's and Google's HOSTED MCP servers are gated" through "writes cells RAW, never formulas." with:

  > Slack and Google are their vendors' HOSTED MCP servers (`mcp.slack.com`; Google's Drive, Docs and Sheets servers, one group, one sign-in), signed in through the company's OWN app (`auth/org_apps.py`), which every company sets up first: a company's own Slack app is internal, which Slack's server requires. Slack posts with the person's USER token (never the bot's). Google writes cells RAW, never formulas, and shares a file only with a company member (`_google_target`).

  Also, in the same paragraph, change "a server that cannot register Handbook signs in through Handbook's own app there (`Preset.client`: GitHub App, Slack app, Google OAuth client)" to say "the company's own Slack app / Google OAuth client".
- Modify: `ARCHITECTURE.md` lines 59, 100, 208, 259, 265 (drop `mcp_host.py`), 344 (drop `HANDBOOK_MCP_URL`); `README.md:84`; `AGENTS.md:43`. Each one says Slack and Google are the vendors' servers, and `app/mcphost` is gone.
- Modify: `SLACK.note` = "Turn on the MCP server in your Slack app (Agents) first. Posts as the person who approves it."

- [ ] **Step 1:** Make the edits above.
- [ ] **Step 2: Check the docs**

Run: `grep -rn "mcphost\|mcp_host\|HANDBOOK_MCP_URL\|gated" CLAUDE.md ARCHITECTURE.md README.md AGENTS.md`
Expected: nothing about Slack or Google MCP.

- [ ] **Step 3: Live run on staging.** On a staging org with its own Slack and Google apps:
  1. Add Slack.
  2. Sign in as the test account.
  3. Turn the post tool on as a write.
  4. Ask Agent mode to post "vendor MCP test" to `#hb-testing`, then approve the card.
  5. Check the message is from the test account, not the bot.
  6. Add Google Workspace and sign in once. Check all three servers list tools.
  7. Write `=1+1` to a test Sheet, and check the cell shows the text `=1+1`.
  8. Sign in with a personal Google account, and check it is refused.
- [ ] **Step 4: Commit, then report to the user** what ran and what each step showed.

```bash
git add CLAUDE.md ARCHITECTURE.md README.md AGENTS.md app/actions/mcp_presets.py
git commit -m "Docs: Slack and Google Agent mode use the vendors' MCP servers"
```

---

## Findings (filled in by Task 0)

Probed 2026-12-14 without a sign-in. Google's servers answer `tools/list` unauthenticated; Slack's needs a token.

- **Slack endpoint:** `https://mcp.slack.com/mcp` answers 401 with `resource_metadata="https://mcp.slack.com/.well-known/oauth-protected-resource"`. Authorization server: `https://mcp.slack.com`.
- **Slack scopes offered:** canvases:read/write, channels:history/read/write, chat:write, emoji:read, files:read/write, groups:history/read/write, im:history/read/write, lists:read/write, mpim:history/read/write, pins:read/write, reactions:read/write, search:read.files/.im/.mpim/.private/.public/.users, todos:read/write, users:read, users:read.email.
- **Slack tools, post tool and channel argument, `auth.test`:** NOT YET CHECKED. This needs the MCP toggle in the staging Slack app (Agents) and a sign-in, done by the user.
- **Google endpoints (confirmed):** `https://drivemcp.googleapis.com/mcp/v1`, `https://docsmcp.googleapis.com/mcp/v1`, `https://sheetsmcp.googleapis.com/mcp/v1`. Each advertises `oauth-protected-resource` metadata, with authorization server `https://accounts.google.com/`.
- **Google scopes:** all three accept `drive.file`. Docs also accepts `documents`, Sheets `spreadsheets`. So keep today's scope: `openid email drive.file documents spreadsheets`, no restricted scope.
- **Drive tools:**
  - Read-only, marked by the server: `download_file_content`, `get_file_metadata`, `get_file_permissions`, `get_shared_drive_metadata`, `list_file_revisions`, `list_recent_files`, `list_shared_drives`, `read_file_content`, `search_files`.
  - Writes: `add_comment_reply`, `copy_file`, `create_file`, `request_access`, `resolve_comment_thread`, `share_file`.
  - Destructive, marked by the server: `trash_file`, `update_file`, `upload_file_revision`.
- **Docs tools:** `read_doc` (read-only), `update_doc` (`documentId`, `requests`, `writeControl`). A doc is created with Drive's `create_file`.
- **Sheets tools:**
  - Read-only: `get_values`, `get_spreadsheet`.
  - Writes: `update_values`, `append_values` (`spreadsheetId`, `range`, `values`), `update_formulas` (`formulas`), `update_spreadsheet` (`requests`: a batchUpdate), `insert_dimension`, `copy_sheet_to_another_spreadsheet`, `batch_clear_values`.
- **No value-input argument exists.** `update_values` / `append_values` take only the values. `update_formulas` writes formulas by design, and `update_spreadsheet` can carry `formulaValue` inside `updateCells`. Whether `update_values` stores `=1+1` as text or as a formula is NOT YET CHECKED; it needs one live write.
- **`share_file` recipient:** exactly one of `emailAddress`, `chatSpaceId`, `permissionId` (`"anyoneWithLink"` makes a public link).
- **Read-only hints:** both Google servers mark their reads, so the Google presets need no `reads` pattern.
