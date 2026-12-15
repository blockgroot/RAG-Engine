# Handbook at Syvora: Admin Guide

For the Syvora Admin. Work through the parts in order; tick every box. Employees get the [User Guide](syvora-user-guide.md).

**Open:** `https://hand-book.vercel.app` · **Support:** `hbook1809@gmail.com` (reply in 1 working day; 4 hours if Handbook is down)

---

## 1. Roles

| Who | Responsible for |
| --- | --- |
| **Handbook team** | Hosting, backups, email delivery, usage limits, approving the organization, fixes, incident notices |
| **Syvora Admin** | Google and Slack apps, choosing and connecting content, people and spaces, onboarding, reporting faults |

Ground rules: only invited `@syvora.com` people join; sign-in is by email link; no sensitive content in the first ingestion; Agent mode starts **off**.

---

## 2. Set up the organization

- [ ] Open the site → **Sign up** → organization **Syvora**, your `@syvora.com` email. The Handbook team approves within 72 hours.
- [ ] Sign in with the emailed link. You are the first admin.
- [ ] **People** → invite a second admin and **promote** them.
- [ ] Google Workspace **Admin console → Apps → Gmail → Spam** → add Handbook's sender as trusted.
- [ ] Check: two people receive sign-in links in their inbox; an invite outside `syvora.com` is refused.

---

## 3. Google app (about 10 min)

Needs a `@syvora.com` Workspace account that can create Cloud projects.

- [ ] Handbook: **Sources → Your company's apps → Google app → Set up**. Keep this page open; it has every value to copy.
- [ ] `console.cloud.google.com/projectcreate` → project **Handbook**.
- [ ] Enable **Drive**, **Docs** and **Sheets** APIs, and **Drive MCP**, **Docs MCP** and **Sheets MCP** (six links in Handbook; the MCP ones are for Agent mode).
- [ ] **Google Auth Platform → Get started**: name **Handbook**, **Audience: Internal**, your email → **Create**.
- [ ] **Clients → Create client** → **Web application** → add **both** redirect URIs from Handbook → **Create**.
- [ ] Paste **Client ID** and **Client secret** into Handbook → **Save**. Card shows **Ready**.
- [ ] Save the secret in Syvora's password manager only.

| Problem | Fix |
| --- | --- |
| redirect_uri_mismatch | Recopy both URIs; wait up to 5 minutes |
| **Internal** greyed out | Use a Syvora Workspace admin account |
| "API has not been used…" | Enable that API, wait, retry |
| Secret lost or exposed | **Add secret** in Google → **Change keys** in Handbook → **Reconnect** Drive; delete the old secret |

---

## 4. Slack app (about 5 min)

Needs permission to install apps in Syvora's Slack.

- [ ] Handbook: **Sources → Your company's apps → Slack app → Set up → Create the Slack app**.
- [ ] Pick Syvora's workspace → **Create**. (Empty box? Use Handbook's template on Slack's **JSON** tab.) If the Request URL fails, continue to **App Settings**.
- [ ] **Basic Information → App Credentials** → copy **Client ID**, **Client Secret**, **Signing Secret** into Handbook → **Save**. Card shows **Ready**.
- [ ] Slack **Event Subscriptions → Retry**. It shows **Verified**.
- [ ] Slack **Agents**: **Slack Model Context Protocol (MCP) Server** is **On** (the template turns it on). Leave **Manage Distribution** off.
- [ ] Save the three values in the password manager.

| Problem | Fix |
| --- | --- |
| Retry fails | Check the Handbook card says **Ready**, retry |
| Secret exposed | Regenerate in Slack → **Change keys** → **Reconnect** |
| Ask a friend never sees replies | Add user scopes `im:history`, `files:read` and user event `message.im`; reinstall |
| Agent mode can't sign in to Slack | Turn **Slack Model Context Protocol (MCP) Server** on under **Agents**; check **Manage Distribution** is off |

---

## 5. Choose content

| Class | Examples | Where |
| --- | --- | --- |
| **General** | Staff policies, guides, product docs, public channels | Company-wide (first ingestion) |
| **Confidential** | Draft HR, team plans, finance, leadership notes | Only in a private space, later |
| **Restricted** | Salaries, HR/medical files, IDs, bank accounts, customer data, passwords, keys | **Never** |

- [ ] Pick the scope: Drive folders, Slack channels, Notion pages, Linear teams, GitHub repos.
- [ ] Move anything Confidential or Restricted out of it.
- [ ] Search it for `password`, `token`, `secret`, `api key`; move them to the password manager and delete them. Handbook doesn't detect these.
- [ ] Drive files shared "anyone at Syvora" and every chosen Notion page are readable by every employee.

Adding content later: classify, clean, Confidential only in a space, then ask one known question to check.

---

## 6. Connect the tools

From **Sources**, in this order:

- [ ] **Drive**: **Connect** → sign in with an account that can open the folders → pick a folder. Add more under **⋯ → Folders**.
- [ ] **Slack**: **Connect** → approve → `/invite @Handbook` in each private channel → pick channels.
- [ ] **Notion**: **Connect** → select **only** the chosen pages.
- [ ] **Linear**: **Connect** → pick teams in Handbook.
- [ ] **GitHub**: **Connect** → **Only select repositories**. Never "All".

Sync starts once scope is saved. **Disconnect deletes everything read from that tool.**

Who sees what: Drive and Slack follow their sharing; Linear, team membership; private GitHub, a linked account; Notion, everyone.

---

## 7. Check ingestion

- [ ] Every tool on **Sources** shows sync finished; the bell shows no errors.
- [ ] One known question per tool answers correctly with the right link.
- [ ] A question about nothing connected says "No answer found".
- [ ] Someone without access to a private file or channel gets no answer from it.
- [ ] `@Handbook` answers in a channel and in a DM.

| Problem | Do this |
| --- | --- |
| Tool stopped syncing | **Reconnect** on its card |
| Restricted content ingested, or someone saw what they shouldn't | Remove it or **Disconnect** the tool, within 1 hour; email support |

---

## 8. People and spaces

- **Joiner:** invite under **People** with the email they use in Slack; add them to their spaces.
- **Leaver:** hand over admin or space ownership (**Make owner**) first, then **Remove**. Access ends at once.
- **Spaces:** a team lead creates one under **Spaces**, invites members, connects Confidential content there.
- **Settings:** **Actions** (Agent mode) off; **Model**: no company key. To enable Agent mode later, turn on read tools first, then chosen write tools.
- **Cleanup:** turn on **Checked weekly** under **Cleanup** once the first sync is done. It lists copies, conflicting figures, old versions, and files nobody edits or uses (Drive and Notion only; copies and old versions only within one tool). You decide each one. A file goes to Drive or Notion Trash only on your **Yes**, signed in as yourself, and can be restored for 30 days. Space owners review their own spaces.

---

## 9. Onboard employees

- [ ] Invite a first group from several teams. Send them the [User Guide](syvora-user-guide.md); ask them to read Part 1 first.
- [ ] They ask real questions in web and Slack and rate answers; one tries **Ask a friend**.
- [ ] Review feedback and unanswered topics in the bell; ask document owners to fill gaps.
- [ ] When it works well, invite everyone and send the User Guide.

---

## 10. Routine

| When | Task |
| --- | --- |
| Weekly | Feedback and unanswered topics; approve or reject **Suggestions**; review **Cleanup** |
| Monthly | Review admins and space owners |
| Quarterly | Re-check every tool's scope against Part 5 |
| Each release | Read "What's new"; tell employees what changed |
