# Handbook: user guide

> For Handbook Cloud and self-hosted alike.

Handbook answers work questions from your company's tools. Every answer names its source. If the answer isn't there, it says so. You only get answers from what you can already open.

## Sign in

1. Open your invitation email and press the link.
2. Next time: enter your work email → **Send sign-in link**.

Links work once and expire after 10 minutes. No passwords.

## The four modes

Open **Ask**. Pick a mode above the box:

| Mode | Use it for |
| --- | --- |
| **Ask** | A cited answer from your documents |
| **Deep** | Questions spanning several documents. Reads them in full. **Extra effort** reads many more (slower, uses more allowance). |
| **Chart** | A chart from your tools and tables |
| **Agent** | Drafts an action you approve. See [Agent mode](#agent-mode). |

## Asking

- Ask like you'd ask a colleague.
- Follow-ups work: "what about contractors?"
- Name a tool to aim the search: "in Slack, what did we decide…".
- "Summarise everything discussed here" reads a whole space or channel.
- Outside topics may get one web search, labelled as web. Only your typed words are sent. (Self-hosted: only if your admin turned it on.)

### Sources

- **One source:** named once under the answer, with a link.
- **Several:** small grey numbers after sentences, matched to the list below.

Open the source when it matters. Documents can be out of date.

### When there's no answer

| You see | Do |
| --- | --- |
| **No answer found** | Rephrase, name the tool, try **Deep**, or **Ask a friend** ([guide](#ask-a-friend)). |
| "…hasn't been shared with you" | Ask the owner for access in that tool. Handbook names the tool, never the document. |
| **Link your GitHub account** | **Account → Link GitHub** for private repos. |

Admins are told, without names, when several people can't get an answer on a topic.

## Charts

Choose **Chart** and describe it: "Linear issues by priority", "commits per week by author".

- Counts tool activity, tables in your documents, and files you attach.
- Numbers come from stored data, never from the AI. If it can't check, it refuses and says why.
- **Table** shows the numbers. **Download PNG**, **Download CSV**.
- Counts only what you can open.

## Files

Drag in or attach: PDF, Word, Excel, CSV, TSV, text, Markdown, JSON. Up to 10 MB each, 5 per chat. No images.

- Answers use your file and company documents together.
- Private to you, in that chat.

## Chats

- **Recent Chats** in the menu. **⋯** → **Rename**, **Pin to top**, **Delete**.
- Private to you. Admins can't read them.
- Deleted automatically 30 days after the last message.

## Model menu and usage ring

- **Answer with** picks the model. Handbook's is the default; your company may add its own.
- The ring shows today's AI allowance left. When empty, it says when you can ask again.

## Slack bot

Your Slack email must match your Handbook account, or the bot asks you to get an invite.

| Where | How | It answers from |
| --- | --- | --- |
| **DM** | Message **Handbook** directly. Reply comes inline. | Everything **you** can open: the company and your spaces. |
| **Channel** | Mention `@Handbook`. Reply comes in a thread. | Only what **every** member of the channel can open. |
| **Thread** | Mention `@Handbook` in the thread. | Same as the channel, plus the thread, read live. |

- **Every question needs the mention** in a channel or thread. Other messages there are never answered.
- **The channel must be one Handbook reads.** If not, the bot says so. A **private** channel: someone types `/invite @Handbook`, then an admin adds it under **Sources**.
- **Something left out?** A channel reply says so under it, naming the tool. Ask in a DM for your own access.
- DMs need Slack connected company-wide. Connected only in spaces: only those spaces' members can DM the bot.
- No citation numbers or thumbs in Slack. Questions up to 4,000 characters.

**Charts.** Ask to *see* one ("show a chart of issues closed per week"). It comes as an image; if the image can't be posted, the numbers come as text. **Open interactive chart** asks the same question in the web app's Chart mode, as you.

**Agent mode** (if your admin turned it on). Start with `agent`, for example `agent file a Linear issue: login page is slow`. Your admin may also allow plain requests. In a DM it drafts as you; in a channel the card is shown only to you and uses only what every member can open. See [Agent mode](#agent-mode).

**Ask a friend.** A colleague's note reaches you as a Slack DM: just reply. The bot then offers you **Share** / **Don't share**. See [If a colleague asked you](#if-a-colleague-asked-you).

## Personal memory

Things you say about yourself ("I'm in the Bangalore office", "keep it short") may be remembered. You'll see **Remembered · Undo**.

- Only used to understand your questions, never as a source.
- Web chat only. Manage it under **Account → Personal memory**.

## Feedback

**Was this helpful?** Thumbs up or down. Down asks why: **Incorrect information**, **Out of date**, **Too long / unhelpful**. Your name isn't shown to admins.

## Account

Under **Account**: your name, **Sign-in email**, **Link GitHub**, personal memory, **Slack for Ask a friend**, **Agent** sign-ins.

## Reports

**Reports → New report.** Say what it should cover, where it reads (company or one space), and **Daily**, **Weekly** or **Monthly**. You get an email; reports are under **Delivered reports**. Private to you.

## Please don't

- Paste or upload passwords, keys or sensitive personal data.
- Treat an answer as newer than its document.

## Ask a friend

When Handbook can't answer, ask a colleague who might know. If they agree, their answer is saved so Handbook answers the next person.

Web chat only (company-wide or in a space).

### If you are asking

#### Send

1. Under **No answer found**, press **Ask a friend**.
2. **Send to**: pick one colleague (anyone in the company, or in the space).
3. **Send by**: **Slack** or **Email**.
4. **Write message**: Handbook drafts a short note about your chat, in your voice.
5. Edit it as you like. Your question is added below it, word for word.
6. **Send**.

Up to 20 a day.

#### Slack or email

| | Slack | Email |
| --- | --- | --- |
| Sent as | A DM from **your own** Slack account | An email from Handbook |
| First time | Press **connect Slack** once, then come back | Nothing |
| Replies | Noticed for 7 days | Go to your inbox (Reply-To you). Not tracked. |

If **Slack** can't be chosen: **Not in your Slack** or **Slack isn't connected here**. Use email.

Stop sending from your Slack: **Account → Slack for Ask a friend → Disconnect**.

#### Private information

If the note may include something from a private document your colleague can't open, you must tick "I approve sending it" before **Send** works.

#### When they reply (Slack)

- The bell: "*name* replied to your question".
- In your chat: "*name* replied on Slack · **View in Slack**".

The reply isn't copied into Handbook.

#### Saving the answer for everyone

- **Slack:** nothing to do. Once their reply answers your question, Handbook asks your colleague whether to share it (only the messages that answer, never "ok" or small talk). Your chat then shows **See where it is**.
- **Email:** the email has an **Answer in Handbook** button. If your colleague answers there, the answer appears in your chat and your bell at once, and they can choose to share it with everyone. A plain email reply goes to your inbox only.

A shared answer is always reviewed by an admin (or the space's owner) before Handbook uses it.

#### If sending failed

| You see | Meaning |
| --- | --- |
| **Failed to send.** | Nothing was sent. **Send again** or **Send by email instead**. |
| "We couldn't confirm the message reached…" | It may have arrived. Ask them before **Send again anyway**. |

### If a colleague asked you

Just reply to their Slack DM. For an email, press **Answer in Handbook**, write your answer, then **Send and share with everyone** or **Send to them only**. (A plain email reply reaches only them.)

On Slack, once your reply answers the question, Handbook's bot asks if you'd like to share it with everyone in the company (or the space). It shows only the messages that answer, as they would be saved.

| Button | Result |
| --- | --- |
| **Share** | Goes to an admin (or the space's owner) for review. Your latest reply is used. |
| **Don't share** | Ends it. Nothing is saved. |

- You can also decide from the bell → **Review**.
- You have 14 days. Then it expires.
- Files in your reply (up to 3) are named in the offer. They're read only after you press **Share**.

### Privacy

- **Only the reply is noticed.** Once someone connects Slack, Slack sends Handbook their DMs (it can't send just one). Handbook keeps only that the colleague replied, when, and a link. Everything else is dropped on arrival.
- **Reply text is read only to offer sharing.** Kept until the colleague decides, at most 14 days. Deleted at once on **Don't share**, **Reject** or **Remove**.
- **Two yeses.** Used only after the colleague's **Share** and the reviewer's **Add to Handbook**.
- **Files are read only after Share.**
- **Space answers stay in the space.**
- **Nothing is sent until you press Send**, and you can edit every word.

## Agent mode

People ask Handbook to **do** things in their tools: file a Linear issue, open a GitHub issue, post in Slack, write a Notion page, add rows to a Google Sheet. Handbook drafts a card. **Nothing is sent until the person approves it**, with their own account.

Off until an admin turns it on.

### Sign in to your tools

1. **Account → Agent → Your sign-ins.**
2. **Sign in** to each tool with your **work** account. Others are refused.

Expired? The bell tells you. Press **Sign in again**.

GitHub: issues and comments only. No code, pull requests or merges.

### Use it

#### Web chat

1. Choose **Agent**, ask in your own words.
2. Up to **5** cards per request. Each shows where it goes and what will be sent.

| Button | Does |
| --- | --- |
| **Approve** | Sends it |
| **Edit** | Change the words (not where it goes) |
| **Ask for changes** | Handbook reworks it |
| **Cancel** | Nothing is sent |

Cards expire after **15 minutes**. Past actions: **Account → Agent → Recent actions**.

#### Slack

Start with `agent` in a DM or a channel. See [Slack bot](#slack-bot). Same four buttons.

### Never

- Nothing runs unattended. Only the asker approves, card by card, before it expires.
- It sends exactly the approved draft, as you.
- Private content never goes somewhere public. A wider or unknown audience needs your tick: "I've read the draft and I'm OK sharing it there."
- Targets and assignees come from your words, a lookup in this request, or the tool's own options. Never from a document.
- No silent retries. An unclear send says "May have gone through. Check before trying again."
- At most 100 approved writes per person per hour.
