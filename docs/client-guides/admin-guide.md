# Handbook Cloud: admin guide

> **Self-hosted?** Start at [deploy/selfhost/docs/INSTALL.md](../../deploy/selfhost/docs/INSTALL.md).

> **Ships with the next release:** Ask a friend reply notifications, the colleague's **Share / Don't share** offer, files in a colleague's reply, and the **Colleague answers** page. The guides describe them already.

Handbook answers your people's questions from your company's tools (Notion, Google Drive, Slack, Linear, GitHub), naming its source. **Handbook Cloud** is run for you: you install nothing. You set up your own Google and Slack apps (about 15 minutes), connect your tools and invite your people.

Also: [User guide](user-guide.md) (every employee, including the [Slack bot](user-guide.md#slack-bot)), [Privacy and security](privacy-and-security.md) (your security reviewer), [Troubleshooting and FAQ](troubleshooting-faq.md). Questions or suspected incidents: the support address you were given at onboarding.

## Getting started

**You'll need:** a work email at your company's main domain; for Drive, a Google Workspace account that can create Cloud projects; for Slack, permission to install apps; for Notion, Linear and GitHub, accounts that see what Handbook should read (GitHub: rights to install apps).

1. **Request your company.** **Set up your company** → **Company name**, **Your work email** → **Request access**. The Handbook team approves it by email.
2. **Sign in.** Work email → **Send sign-in link** → open the link (works once, for 10 minutes). You are the **first admin**.
3. **Your domain is fixed.** It comes from your email (`ana@example.com` → `example.com`). Only that exact domain can be invited; personal addresses and subdomains are refused.

### Setup order

| Step | Where |
| --- | --- |
| 1. Add a second admin | **People** ([Admins](#admins)) |
| 2. Your Google app | **Sources → Your company's apps** ([steps](#your-companys-google-app)) |
| 3. Your Slack app | **Sources → Your company's apps** ([steps](#your-companys-slack-app)) |
| 4. Connect tools, choose what they read | **Sources** ([steps](#connect-each-tool)) |
| 5. Test answers after the first sync | **Ask** ([checklist](#go-live-checklist)) |
| 6. Spaces for private team areas | **Spaces** ([steps](#spaces)) |
| 7. Agent mode (starts **off**) | **Actions** ([steps](#agent-mode)) |
| 8. Model and limits | **Model** ([steps](#model)) |
| 9. Invite a first group, then everyone | **People** ([steps](#inviting-people)) |

### Clean up before connecting

- [ ] Start with content every employee may read.
- [ ] Keep out salaries, HR files, health records, ID documents, customer personal data.
- [ ] Search chosen content for `password`, `token`, `secret`, `api key`; move them to a password manager.
- [ ] Check Drive files shared company-wide or by link, and every Notion page you'll share: everyone can get answers from them.
- [ ] Put confidential team content in a space.

### Go-live checklist

- [ ] You and a second admin can sign in; sign-in emails land in the inbox; an invite outside your domain is refused.
- [ ] Google and Slack apps show **Ready**; Slack **Event Subscriptions** says **Verified**.
- [ ] Each tool is connected, scope chosen, first sync finished. The bell shows nothing needing attention.
- [ ] One known question per tool gets the right answer and source; a question about nothing you connected gets "No answer found".
- [ ] Someone without access to a private Drive file, private channel or space gets no answer from it.
- [ ] `@Handbook` answers in a channel it was invited to, and in a DM.
- [ ] A first group from several teams used it for real work, and people with private repos linked GitHub (**Account → Link GitHub**).
- [ ] Everyone got the [User guide](user-guide.md).

## Connecting your tools

Admins on **Sources** (company-wide); space owners on the space's page, under **Sources for this space**.

Drive and Slack need your own app first (below). Notion, Linear and GitHub use Handbook's apps.

### Your company's Google app

About 10 minutes. **Sources → Your company's apps → Google app → Set up** shows every link and value; keep it open.

1. In [Google Cloud](https://console.cloud.google.com/projectcreate), with a company account, create a project named **Handbook**.
2. **Enable** four APIs in it: Google Drive, Docs, Sheets, Forms.
3. **Google Auth Platform → Get started.** Name **Handbook**, your support email, **Audience: Internal**.
4. **Clients → Create client → Web application**, name **Handbook**. Under **Authorized redirect URIs** add **both** addresses Handbook shows (ending `/api/auth/google/callback` and `/api/act/mcp/callback`, the second for Agent mode). **Create**.
5. Paste the **Client ID** and **Client secret** into Handbook → Save. The card shows **Ready**. Keep the secret in your password manager.

New keys later: **Change keys**, then **Reconnect** Google Drive.

### Your company's Slack app

About 5 minutes.

1. **Sources → Your company's apps → Slack app → Set up → Create the Slack app.** Slack opens with everything filled in.
2. Pick your workspace → **Next** → **Create**. (Empty box? Press **Slack shows an empty box instead?** and paste the template under **From a manifest → JSON**.)
3. "Request URL did not answer" is expected here.
4. **Basic Information → App Credentials**: copy **Client ID**, **Client Secret**, **Signing Secret** into Handbook → Save. The card shows **Ready**.
5. **Event Subscriptions → Retry**. It should say **Verified**.

| What the app asks for | |
| --- | --- |
| Redirect URLs | Connecting Slack (also each person's **Connect Slack** for Ask a friend), and Agent mode |
| Bot scopes | `channels:history`, `channels:read`, `channels:join`, `groups:history`, `groups:read`, `im:history`, `im:read`, `mpim:history`, `mpim:read`, `users:read`, `users:read.email`, `chat:write`, `app_mentions:read`, `files:write`, `im:write` |
| User scopes | `channels:read`, `groups:read`, `channels:history`, `groups:history`, `users:read`, `users:read.email`, `chat:write`, `im:write`, `im:history`, `files:read`. Used only when a person signs in for Ask a friend or Agent mode. |
| Bot events | `app_mention`, `message.im`, `message.channels`, `message.groups` |
| User events | `message.im` |
| Interactivity | On (Agent mode buttons, Ask a friend's **Share** / **Don't share**) |

#### Slack app created before 1 December 2026

Ask a friend needs `im:history`, `files:read` and the user event `message.im` to notice replies. Add them:

1. **OAuth & Permissions → User Token Scopes**: add `im:history`, `files:read` (and `chat:write`, `im:write`, `users:read`, `users:read.email` if missing).
2. **Event Subscriptions → Subscribe to events on behalf of users**: add `message.im` → **Save Changes**.
3. Reinstall if Slack asks.

What Handbook does with those messages: [Privacy and security](privacy-and-security.md#slack-direct-messages).

### Connect each tool

| Tool | Steps | Handbook reads | Change later |
| --- | --- | --- | --- |
| Google Drive | **Connect**, sign in with a company account that can open the whole folder (ideally owner or editor, so every file's sharing is readable), choose **one folder**. | Docs, PDFs, Word, Sheets, Excel, CSV | **Change folder** (files outside it are dropped) |
| Slack | **Connect** for your workspace. In each **private** channel type `/invite @Handbook` first (public ones are joined automatically). Pick channels → **Save channels**. Invite `@Handbook` wherever people will ask it. | Conversations, last 90 days, then kept current | **Change channels** |
| Notion | **Connect**, then select **only** the pages Handbook should read. | Pages, with their tables and inline databases | Share or unshare pages in Notion |
| Linear | **Connect**, sign in, pick the teams **in Handbook** (Linear grants all). | Issues, with status, assignee, priority, labels, comments | **Change teams** |
| GitHub | **Connect company account** (in a space: **Connect personal account**), install on **Only select repositories**. Company and each space need **different** GitHub accounts. | Read live: commits, pull requests, reviews, branches, READMEs | Change repos on GitHub, then **Refresh list** |

The Slack bot answers only people whose Slack email has a Handbook account. Each person links their own GitHub (**Account → Link GitHub**) to get answers about private repos.

### Who can see what

| Tool | Who gets answers |
| --- | --- |
| Google Drive | People each file is shared with. Company-wide or link-shared files: everyone. Google Groups are not followed: only direct shares count. |
| Slack | Public channels: everyone. Private channels: members. |
| Linear | Open teams: everyone. Private teams: members and Linear workspace admins. |
| GitHub | Public repos: everyone. Private repos: people whose linked GitHub account can open them. Charts too. |
| Notion | Everyone in the company, or the space. |

"Everyone" means the company, or the space when connected in a space. Removed access applies at the next sync.

> **Notion has no per-page permissions.** Everyone can get answers from every page you share. For restricted pages, connect Notion inside a space.

### Freshness and disconnecting

- Slack, Notion, Drive and Linear changes start a sync by themselves (measured: Slack about 20 s, Notion about 30 s, Drive about 3 min). All are checked hourly too; **Update** on a card syncs now. GitHub is always read live.
- **Disconnect** deletes everything indexed from that tool. Connecting again syncs from scratch.

## People and spaces

**Admins** can do everything a member can, plus **Sources**, **Model**, **People**, **Colleague answers** and **Actions** (the **Company** menu). They can't read anyone's chats or Agent drafts, and see a space only if they're a member.

### Inviting people

**People → Invite someone** → work email → **Send invite**. Use the email they use in **Slack** and in **Drive** sharing. People change their own email under **Account → Sign-in email**; the old address is kept.

### Admins

- Promote or demote on **People**; it applies at once. Keep at least two. The last admin can't be demoted or removed.
- **Remove** ends someone's access at once, everywhere. First hand over any space they own (**Make owner**); if they connected a tool, reconnect it with another account.

### Spaces

A private area with its own members, tools and chats. Company-wide Ask never sees it; non-members are refused. **Anyone can create one** and becomes its owner.

1. **Spaces → New space**, name it.
2. **People in this space**: invite company members by email. (Slack card → **Invite members** lists a channel's members.)
3. **Sources for this space**: connect tools ([how](#connect-each-tool)).
4. Test: a member gets answers; a non-member doesn't.

Owners invite and remove members, connect tools, set Agent mode for the space, and review its **Colleague answers** and unanswered topics. **Make owner** adds another; keep two. **Delete this space** removes its tools, documents and chats. **Can't be undone.**

## Running Handbook

### Model

| On **Model** | What it does |
| --- | --- |
| Handbook's model | Always offered, and the default. Nothing to set up. |
| **Connect your company's key** | Optional. Pick the **Provider**, paste the **API key**. Checked first, stored encrypted. **Remove** deletes it. |
| **Choose models** | Which of the key's models people can pick. At most **20**. **Refresh models** re-reads the list; new models start off. |
| **Usage limits** | Tokens per minute and per day, per person and company, on **your key only**. 0 = no limit. |

Handbook's own model has a daily AI budget per person and company, set by the Handbook team; answers on your key don't count against it. People see what's left on the [usage ring](user-guide.md#model-menu-and-usage-ring). Often hitting it? Contact support.

### The bell

Shows only what **you** can fix: company items to admins, a space's to its owners.

| Item | Do |
| --- | --- |
| "*Tool* needs reconnecting" | **Reconnect** on its card in **Sources** |
| "*Tool* is connected but indexing nothing" | Choose its folder, channels or teams |
| "*N* people couldn't get an answer about …" | Write the missing document, or connect where it lives |
| "*N* people marked answers about … wrong" | Update the document behind it |
| "*Document* contains text that looks like instructions to an AI" | It's left out of answers. Fix the text in its tool. |
| "*N* suggested answers to review" | [Review them](#reviewing-colleague-answers) |

**Unanswered topics:** a topic appears when, in **14 days**, **3** different people couldn't get an answer, or **2** marked its answers wrong. Different wordings are grouped; you see counts, never names. **Mark as handled** hides it until it's asked again.

### Updates

Handbook Cloud is kept current by the Handbook team; nothing to install. After a release, admins see **What's new** beside the chat modes for a week: read it and tell people about changes.

### Routine

Weekly: the bell and **Colleague answers**. Monthly: who is admin or space owner. Quarterly: what each tool reads, including every shared Notion page.

## Agent mode

On **Actions**:

1. Turn on **Agent mode for your company**.
2. Under **Tools**, **Add** Linear, Notion, GitHub, Slack or Google Workspace. Other tools: [add an MCP server](#add-another-mcp-server).
3. Turn on each tool's actions. **All start off.** Turn on **Read** first, then the **Write** ones you want. **Turn all on** / **Turn all off** act on a whole tool.
4. **Agent mode in Slack**: `agent …` works once the company switch is on; the separate **DMs** and **channels** switches also allow plain-word requests.

**Read** looks things up while drafting, with no card. **Write** changes something, always with a card. **Destructive** deletes or overwrites; its card says it can't be undone.

Each person signs in to each tool with their own work account (**Account → Agent**). An action whose definition changes is turned off again. **Remove** a tool to forget everyone's sign-in. Admins see switches only, never what people drafted. How people use it: [User guide](user-guide.md#agent-mode).

### Add another MCP server

The server must be at a public `https://` address and either need no sign-in or support MCP's standard sign-in (dynamic client registration with PKCE).

1. **Actions → + Custom server**: a **Name** and the **MCP server address** → **Add**.
2. Needs sign-in? Sign in yourself (**Account → Agent → Your sign-ins**), then **Refresh tools**.
3. Turn on its tools. Only tools the server marks read-only can be **Read**.
4. Each person signs in with their **own** account the first time. No app or key to create: Handbook registers itself with the server.

### In a space (owners)

Space page → **Agent mode**: turn **Allow Agent mode in this space** off, or switch off single tools. A tool shows only if it's connected in the space. A space can narrow what the company allows, never widen it.

## Reviewing colleague answers

Shared answers wait on **Colleague answers**: in the menu for company chats (admins), on the space's page for space chats (owners). The bell says when one is waiting.

| Button | Result |
| --- | --- |
| **Add to Handbook** | Live: Handbook answers that question from it. Edit the text first if needed. |
| **Add and replace the old one** | Shown when a very similar answer is live. Replaces it. |
| **Reject** | Not added. Text and files deleted. |
| **Remove from Handbook** | Takes a live answer out. |

Files: open each to see what was read. Untick **Add the files to Handbook too** to leave them out. A file Handbook couldn't read says why and isn't added.
