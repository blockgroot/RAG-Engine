# Handbook Cloud: admin guide

> **Ships with the next release:** Ask a friend reply notifications, the colleague's **Share / Don't share** offer, files in a colleague's reply, and the **Colleague answers** page. The guides describe them already.

Handbook is a workplace assistant. Your company connects the tools where its knowledge lives (Notion, Google Drive, Slack, Linear and GitHub), and your people ask questions in plain words, in the web app or in Slack. Every answer comes from your own documents and names its source. When the answer isn't there, Handbook says so instead of guessing. Each person only gets answers from what the tool already lets them see. Handbook can also draw charts from your tools and documents, email scheduled reports, draft actions in your tools that run only after you approve them (Agent mode), and help you ask a colleague when it can't answer (Ask a friend).

**Handbook Cloud** is the hosted version: the Handbook team runs it for you. Your company installs nothing. You set up your own Google and Slack apps (about 15 minutes in all), connect your tools and invite your people.

## The guides

| Guide | For |
| --- | --- |
| Admin guide (this one) | Admins and space owners: setup, tools, people, day-to-day care |
| [User guide](user-guide.md) | Every employee: asking, charts, Ask a friend, Agent mode |
| [Privacy and security](privacy-and-security.md) | Your security reviewer, before go-live |
| [Troubleshooting and FAQ](troubleshooting-faq.md) | Everyone, when something doesn't work |

Send questions, problems or suspected incidents to the Handbook support address you were given at onboarding.

## Getting started

For the person setting Handbook up. From first sign-in to go-live.

### You'll need

- A work email at your company's main domain.
- **Drive:** a Google Workspace account that can create Cloud projects.
- **Slack:** permission to install Slack apps.
- **Notion, Linear, GitHub:** accounts that can see what Handbook should read. GitHub: rights to install apps.

### 1. Request your company

1. Open Handbook → **Set up your company**.
2. Enter **Company name** and **Your work email** → **Request access**.
3. The Handbook team approves it. You get an email.

### 2. Sign in

Enter your work email → **Send sign-in link** → press the link in the email. It works once, for 10 minutes. You are now the **first admin**.

#### The email domain rule

Your domain comes from the first admin's email (`ana@example.com` → `example.com`).

- Only that exact domain can be invited or used for an email change.
- Personal addresses and subdomains are refused: "Only @example.com addresses can join this company."

### 3. Setup order

| Step | Where | Guide |
| --- | --- | --- |
| 1. Add a second admin | **People** | [People and spaces](#people-and-spaces) |
| 2. Your company's Google app | **Sources → Your company's apps** | [Connecting](#your-companys-google-app) |
| 3. Your company's Slack app | **Sources → Your company's apps** | [Connecting](#your-companys-slack-app) |
| 4. Connect tools, choose what they read | **Sources** | [Connecting](#connecting-your-tools) |
| 5. Test answers after the first sync | **Ask** | Checklist below |
| 6. Spaces for private team areas | **Spaces** | [People and spaces](#spaces) |
| 7. Agent mode (starts **off**) | **Actions** | [Agent mode for admins](#agent-mode-for-admins) |
| 8. Model and limits | **Model** | [Running Handbook](#model) |
| 9. Invite a first group, then everyone | **People** | [People and spaces](#inviting-people) |

The first sign-in shows these as three steps: **Connect**, **Bring in documents**, **Invite people**.

**Menu:** everyone sees **Ask**, **Spaces**, **Reports**. Admins also see **Company**: **Sources**, **Model**, **People**, **Colleague answers**, **Actions**.

**Why your own Google and Slack apps?** An *Internal* Google app needs no Google review and only your accounts can use it. Your own Slack app reads at full speed. Notion, Linear and GitHub use Handbook's apps.

### 4. Clean up before connecting

- [ ] Start with content every employee may read.
- [ ] Keep out salaries, HR files, health records, ID documents, customer personal data.
- [ ] Search chosen content for `password`, `token`, `secret`, `api key`. Move them to a password manager and delete them. Handbook doesn't do this for you.
- [ ] Check Drive files shared company-wide or by link: everyone can get answers from them.
- [ ] Check every Notion page you'll share: everyone can get answers from it.
- [ ] Put confidential team content in a space.

### 5. Go-live checklist

**Company**

- [ ] You and a second admin can sign in.
- [ ] An invite outside your domain is refused.
- [ ] Sign-in emails land in the inbox, not spam.

**Tools**

- [ ] Google app and Slack app show **Ready**. Slack **Event Subscriptions** says **Verified**.
- [ ] Each tool is connected with its scope chosen, and shows a finished sync.
- [ ] The bell shows nothing needing attention.

**Answers and access**

- [ ] One known question per tool gets the right answer and source.
- [ ] A question about nothing you connected gets "No answer found".
- [ ] Someone without access to a private Drive file, private channel or space gets no answer from it.

**Slack**

- [ ] `@Handbook` answers in a channel it was invited to, and in a DM.

**People**

- [ ] A first group from several teams used it for real work and rated answers.
- [ ] People with private repos linked GitHub (**Account → Link GitHub**).
- [ ] Everyone got the [User guide](user-guide.md) and [Ask a friend](user-guide.md#ask-a-friend).

## Connecting your tools

For admins (company-wide) and space owners (on the space's page, under **Sources for this space**).

The **Sources** page has three parts:

- **Your company's apps**: your Google and Slack apps. Set up once.
- **Your connections**: one card per connected tool, with who can see it and its last sync.
- **Add a source**: tools not connected yet.

### At a glance

| Tool | Set up first | You choose | Handbook reads |
| --- | --- | --- | --- |
| Google Drive | Your Google app | One folder | Docs, PDFs, Word, Sheets, Excel, CSV |
| Slack | Your Slack app | Channels | Conversations, last 90 days, then kept current |
| Notion | Nothing | Pages, on Notion's screen | Pages, with their tables and inline databases |
| Linear | Nothing | Teams, in Handbook | Issues, with status, assignee, priority, labels, comments |
| GitHub | Nothing | Repos, when installing the app | Read live: commits, pull requests, reviews, branches, READMEs |

### Your company's Google app

About 10 minutes. Needs a Google Workspace account that can create Cloud projects.

1. **Sources → Your company's apps → Google app → Set up.** Keep it open: it has every value and link.
2. In Google Cloud, create a project named **Handbook**.
3. Enable the four services Handbook links to: Drive, Docs, Sheets, Forms.
4. **Google Auth Platform → Get started.** Name **Handbook**, **Audience: Internal**.
5. **Create client → Web application**, name **Handbook**. Add **both** redirect addresses from Handbook. **Create**.
6. Paste the **Client ID** and **Client secret** into Handbook. Save. The card shows **Ready**.
7. Keep the secret in your password manager.

New keys later: **Change keys**, then **Reconnect** Google Drive.

### Your company's Slack app

About 5 minutes. Needs permission to install Slack apps.

1. **Sources → Your company's apps → Slack app → Set up → Create the Slack app.**
2. In Slack, pick your workspace → **Next** → **Create**.
   - Empty box? Press **Slack shows an empty box instead?** and paste the template under **From a manifest → JSON**.
3. "Request URL did not answer" is expected here. Go to the app settings.
4. **Basic Information → App Credentials**: copy **Client ID**, **Client Secret**, **Signing Secret** into Handbook. Save. The card shows **Ready**.
5. **Event Subscriptions → Retry.** It should say **Verified**.
6. Keep the three values in your password manager.

#### What the app asks for

| | |
| --- | --- |
| Bot scopes | `channels:history`, `channels:read`, `channels:join`, `groups:history`, `groups:read`, `im:history`, `im:read`, `mpim:history`, `mpim:read`, `users:read`, `users:read.email`, `chat:write`, `app_mentions:read`, `files:write`, `im:write` |
| User scopes | `channels:read`, `groups:read`, `channels:history`, `groups:history`, `users:read`, `users:read.email`, `chat:write`, `im:write`, `im:history`, `files:read` |
| Bot events | `app_mention`, `message.im`, `message.channels`, `message.groups` |
| User events | `message.im` |
| Interactivity | On (Agent mode buttons, Ask a friend's **Share** / **Don't share**) |

User scopes are used only when a person signs in to Slack for Ask a friend or Agent mode.

#### Ask a friend needs two user scopes and one user event

Without `im:history`, `files:read` and the user event `message.im`, Ask a friend can't tell people a colleague replied. New apps have them. **App created before 1 December 2026?**

1. **OAuth & Permissions → User Token Scopes**: add `im:history`, `files:read` (and `chat:write`, `im:write`, `users:read`, `users:read.email` if missing).
2. **Event Subscriptions → Subscribe to events on behalf of users**: add `message.im` → **Save Changes**.
3. Reinstall if Slack asks.

What Handbook does with those messages: [Privacy and security](privacy-and-security.md#slack-direct-messages).

### Google Drive

1. **Google Drive → Connect.**
2. Sign in with a company account that can open the whole folder. Ideally an owner or editor, so Handbook can read every file's sharing.
3. Choose the folder (search or paste a link). The first sync starts.

Change it: **Change folder**. Files outside the new folder are dropped.

### Slack

1. **Slack → Connect**, approve for your workspace.
2. In each **private** channel you want, type `/invite @Handbook` first. (Public channels are joined automatically.)
3. Pick channels → **Save channels**. The first sync starts.
4. Invite `@Handbook` to every channel where people will ask it.

Change it: **Change channels**. The bot answers only people whose Slack email has a Handbook account.

### Notion

1. **Notion → Connect.**
2. On Notion's screen, select **only** the pages Handbook should read.

Change it: open Notion from the card and share or unshare pages.

> **Notion has no per-page permissions.** Everyone in the company (or the space) can get answers from every page you share. For restricted pages, connect Notion inside a space.

### Linear

1. **Linear → Connect**, sign in.
2. Pick the teams **in Handbook** (Linear's sign-in grants all teams).

Change it: **Change teams**.

### GitHub

1. **GitHub → Connect company account** (in a space: **Connect personal account**).
2. Install on **Only select repositories** and choose them.
3. Later changes: change repos on GitHub, then **Refresh list** on the card.

- Company and each space need **different** GitHub accounts.
- Each person links their own GitHub under **Account → Link GitHub** to get answers about private repos.

### Who can see what

| Tool | Who gets answers |
| --- | --- |
| Google Drive | People each file is shared with. Company-wide or link-shared files: everyone. Google Groups are not followed: only direct shares count. |
| Slack | Public channels: everyone. Private channels: members. |
| Linear | Open teams: everyone. Private teams: members and Linear workspace admins. |
| GitHub | Public repos: everyone. Private repos: people whose linked GitHub account can open them. Charts too. |
| Notion | Everyone in the company, or in the space. |

"Everyone" means the company, or the space when connected in a space. Removed access applies at the next sync.

### Freshness

| Tool | Updates |
| --- | --- |
| Slack, Notion, Drive, Linear | Changes start a sync by themselves. Measured: Slack about 20 s, Notion about 30 s, Drive about 3 min. |
| All | Checked every hour too. **Update** on a card syncs now. |
| GitHub | Always read live. |

### Disconnecting

**Disconnect** on the card deletes everything indexed from that tool. Connecting again syncs from scratch.

## People and spaces

For admins and space owners.

### Roles

| Role | Can |
| --- | --- |
| **Admin** | All a member can, plus **Sources**, **Model**, **People**, **Colleague answers**, **Actions**, and the company's bell items |
| **Member** | Ask, Chart, Agent (if allowed), create spaces, reports, Ask a friend |

Admins can't read anyone's chats or Agent drafts, and see a space only if they're a member.

### Inviting people

**People → Invite someone** → work email → **Send invite**. They get a sign-in link.

- Company domain only.
- Use the email they use in **Slack** (the bot needs it) and in **Drive** sharing.

### Admins

- Promote or demote from **People**. Changes apply at once.
- The last admin can't be demoted or removed.
- Keep at least two admins.

### Removing someone

**People → Remove**. Access ends at once, in every space.

First: promote a replacement admin, and hand over any space they own (**Make owner**). You can't remove yourself.

### Email changes

People change their own under **Account → Sign-in email**, confirming from the new address. Company domain only. The old address is kept, so old shares still work.

### Spaces

A private area for a team or project, with its own members, tools and chats.

- Answers come only from the space's own tools. Company-wide Ask never sees them.
- Non-members can't open it.
- Members see everything connected there, still subject to each document's sharing.

#### Owners

- **Anyone can create a space** (**Spaces → New space**) and becomes its owner.
- Owners invite and remove members, connect tools, set Agent mode for the space, review **Colleague answers**, and see the space's unanswered topics.
- **Make owner** adds another owner. Keep two.

#### Set up a space

1. **Spaces → New space**, name it.
2. **People in this space**: invite by work email. They must already be in the company. (Slack card → **Invite members** lists a connected channel's members.)
3. **Sources for this space**: connect tools ([how](#connecting-your-tools)).
4. Test: a member gets answers; a non-member doesn't.

#### Remove or delete

- **Remove** a member: they leave the space only.
- **Delete this space** (owners): removes its access, tools, documents and chats. Company content is untouched. **Can't be undone.**

### Joiners and leavers

| | Steps |
| --- | --- |
| Joiner | Invite with their Slack email. Ask space owners to add them. Private repos: **Link GitHub**. |
| Leaver | Replace them as admin or space owner. **Remove** on their last day. If they connected a tool, reconnect it with another account. |

## Running Handbook

Day-to-day tasks for admins after go-live.

### Model

Open **Model**.

| Setting | What it does |
| --- | --- |
| Handbook's model | Always offered, and the default. Nothing to set up. |
| **Connect your company's key** | Optional. Pick the **Provider**, paste the **API key**. Handbook checks it first and stores it encrypted; only the last four characters are shown afterwards. |
| **Choose models** | Turn on which of the key's models your people can pick. At most **20**. |
| **Refresh models** | Re-reads the key's model list. New models start off. |
| **Usage limits** | Tokens per minute and per day, per person and for the whole company, on **your key only**. 0 = no limit. |
| **Remove** | Deletes the key. Everyone is back to Handbook's model. |

Answers on your own key don't count against Handbook's daily budget.

### Limits and budgets

- Handbook's own model has a **daily AI budget** per person and per company, set by the Handbook team.
- Each person sees what's left as a ring on the model button. See the [User guide](user-guide.md#model-menu-and-usage-ring).
- If people often hit the limit, contact Handbook support.

### The bell

The bell shows only what **you** can fix: company items to admins, a space's items to its owners.

| Item | What to do |
| --- | --- |
| "*Tool* needs reconnecting" | Press **Reconnect** on its card in **Sources**. |
| "*Tool* is connected but indexing nothing" | Choose its folder, channels or teams. |
| "*N* people couldn't get an answer about …" | Open it. Write the missing document or connect where it lives. |
| "*N* people marked answers about … wrong" | The document behind it may be out of date. |
| "*Document* contains text that looks like instructions to an AI" | Handbook leaves it out of answers. Fix the text in its tool. |
| "*N* suggested answers to review" | See [Ask a friend](#reviewing-colleague-answers). |

Dismiss one item, or **Clear all**. A dismissal is kept in that browser only.

### What we couldn't answer

Open it from a bell item. A topic appears when, in **14 days**, **3** different people couldn't get an answer, or **2** marked its answers wrong.

- Questions asked in different words are grouped into one topic.
- Each topic shows how people asked and whether anything came close.
- You see counts, never names.
- **Mark as handled** hides it until it's asked again.

Space topics go to that space's owners.

### Reports

Any member can set up personal reports under **Reports**. See the [User guide](user-guide.md#reports). They are private to the person who made them.

### Removing access

| To | Do |
| --- | --- |
| Remove a person | **People → Remove**. Access ends at once. |
| Remove someone from a space | Space page → **People** → **Remove**. |
| Stop a tool | **Sources → Disconnect**. Its indexed content is deleted. |
| Delete a space | Space page → **Delete this space**. Can't be undone. |

Details: [People and spaces](#people-and-spaces).

### Routine

| How often | Task |
| --- | --- |
| Weekly | Check the bell. Send missing-document topics to their owners. |
| Monthly | Review who is an admin and who owns each space. |
| Quarterly | Re-check what each tool reads, including every shared Notion page. |
| After a release | Read the **What's new** notice beside the chat modes. Tell people about changes. |

## Agent mode for admins

### Turn it on

Open **Actions**.

1. Turn on **Agent mode for your company**.
2. Under **Tools**, press **Add** for Linear, Notion, GitHub, Slack or Google. Other tools: type a name and its **MCP server address** → **Add**.
3. Turn on each tool's actions. **All start off.**

| Label | Meaning |
| --- | --- |
| **Read** | Looks things up while drafting. No card. |
| **Write** | Changes something. Always a card. |
| **Destructive** | Deletes or overwrites. Card says it can't be undone. |

- Turn on **Read** actions first, then the **Write** ones you want.
- **Turn all on** / **Turn all off** act on a whole tool.
- An action whose definition changes is turned off again.
- **Remove** a tool to forget everyone's sign-in to it.

4. **Agent mode in Slack**: separate switches for **DMs** and **channels**. The web chat is always on once the company switch is.

Admins see switches only, never what people drafted or sent.

### In a space (space owners)

On the space's page → **Agent mode**:

- Turn **Allow Agent mode in this space** off if you don't want it.
- Switch off any tool for your space.
- A tool shows only if it's connected in the space.

A space can narrow what the company allows, never widen it.

## Reviewing colleague answers

Shared answers wait on **Colleague answers**: in the menu for company chats (admins), on the space's page for a space's chats (owners). The bell says when one is waiting.

| Button | Result |
| --- | --- |
| **Add to Handbook** | Live. Handbook answers that question from it. Edit the text first if needed. |
| **Add and replace the old one** | Shown when a very similar answer is live. Replaces it. |
| **Reject** | Not added. Text and files deleted. |
| **Remove from Handbook** | Takes a live answer out. |

Files: open each to see what was read. Untick **Add the files to Handbook too** to leave them out. A file Handbook couldn't read says why and isn't added.

