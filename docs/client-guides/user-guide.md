# Handbook user guide

Handbook answers your work questions from your company's tools, such as Notion, Google Drive, Slack, Linear and GitHub. Every answer tells you where it came from. If the answer isn't in your company's tools, Handbook says so instead of guessing.

You only get answers from what you're already allowed to open.

## Signing in

1. Open your invitation email and press the link.
2. Next time, enter your work email and press **Send sign-in link**.

There are no passwords. Each link works once, for 10 minutes. If it doesn't arrive, check your spam folder.

## Asking a question

Type your question in the box, the way you'd ask a colleague.

- **Follow-ups work.** After an answer about leave, you can ask "what about contractors?"
- **Name a tool** to search only there: "in Slack, what did we decide about the launch date?"
- **Ask for a summary** of a space or a channel: "summarise everything discussed here".

### Modes

Above the box, choose how Handbook should work:

| Mode | Use it for |
| --- | --- |
| **Ask** | Most questions. A short answer with its source. |
| **Deep** | Questions that need several documents read in full. Slower. **Extra effort** reads even more. |
| **Chart** | Seeing numbers as a chart. See [Charts](#charts). |
| **Agent** | Getting something done in a tool, such as filing an issue. See [Agent mode](#agent-mode). |

### Sources

- **One source** is named once under the answer, with a link.
- **Several sources** show as small numbers after sentences, matched to the list under the answer.

Open the source when it matters. A document can be out of date.

An answer saved from a colleague is labelled **Suggested answer** (see [Ask a friend](#ask-a-friend)).

### When there's no answer

| You see | What to do |
| --- | --- |
| **No answer found** | Rephrase, name the tool, try **Deep**, or **Ask a friend** |
| "…hasn't been shared with you" | Ask the document's owner for access in that tool, then ask again |
| **Link your GitHub account** | Go to **Account → Link GitHub** to get answers about private code |
| "You've reached today's AI limit" | Wait. It refills during the day, and the ring next to the model menu says when |

## Charts

Choose **Chart** and describe what you want to see, for example "Linear issues by priority" or "commits per week by author".

- Charts can count activity in your tools, tables inside your documents, and spreadsheets you attach.
- The numbers are counted from your data, never made up by AI. If Handbook can't count something reliably, it says why instead of drawing a chart.
- Under the chart: **Table** shows the numbers; **Download PNG** and **Download CSV** save them.
- A chart only counts what you're allowed to open.

## Files

Drag a file into the chat or press attach. Handbook answers using your file together with your company's documents.

- PDF, Word, Excel, CSV, text, Markdown and JSON files, up to 10 MB each and 5 per chat. No images.
- Your files are private to you and that chat.

## Your chats

- Past chats are under **Recent Chats** in the menu. Use **⋯** to rename, pin or delete one.
- Your chats are private. Admins can't read them.
- A chat is deleted 30 days after its last message.

## Spaces

A space is a private area for a team, with its own members, tools and chats. Open one from **Spaces**. Inside a space, Handbook answers only from that space's tools.

Anyone can create a space with **Spaces → New space**. You become its owner and can invite people and connect tools to it.

## Handbook in Slack

Your Slack email must be the same as your Handbook email.

| Where | How | Answers from |
| --- | --- | --- |
| **Direct message** | Message the **Handbook** app | Everything you can open |
| **Channel** | Mention `@Handbook` in your message. It replies in a thread. | Only what everyone in that channel can open |
| **Thread** | Mention `@Handbook` in the thread | The same, plus the thread itself |

- In a channel, Handbook only answers messages that mention it.
- If Handbook doesn't answer in a channel, someone needs to invite it: type `/invite @Handbook`.
- If a channel answer says something was left out, ask in a direct message to use your own access.
- To get a chart, ask to see one: "show a chart of issues closed per week". **Open interactive chart** opens it in the web app.
- To use Agent mode, start your message with `agent`, for example `agent file a Linear issue: login page is slow`.

## Ask a friend

When Handbook can't answer, you can ask a colleague who might know. If they agree, and an admin approves it, their answer is saved so Handbook can answer the next person who asks.

### Asking a colleague

1. Under **No answer found**, press **Ask a friend**.
2. Choose one colleague.
3. Choose **Slack** or **Email**.
4. Press **Write message**. Handbook writes a short note for you. Change it as you like. Your question is added below it.
5. Press **Send**.

If the note might include something your colleague isn't allowed to open, Handbook asks you to tick a box to confirm before it sends.

**By Slack**, the note is a direct message from your own Slack account. The first time, Handbook asks you to connect Slack. When your colleague replies, you get a notification in the bell, with a link to the conversation in Slack.

**By email**, the note comes from Handbook, and replies go to your own inbox. The email also has an **Answer in Handbook** button. If your colleague answers there, the answer appears straight in your chat.

You can send up to 20 a day. To stop sending from your Slack account, go to **Account → Slack for Ask a friend → Disconnect**.

### If a colleague asks you

- **On Slack**, just reply to their message. If your reply answers the question, the Handbook app asks whether you'd like to share it with everyone. It shows exactly what would be saved. Press **Share** or **Don't share**.
- **By email**, press **Answer in Handbook**, type your answer, then choose **Send and share with everyone** or **Send to them only**. If you reply to the email instead, your answer goes only to them.

A shared answer is checked by an admin (or the space's owner) before Handbook uses it. You have 14 days to decide. If you don't, nothing is saved.

### What's kept private

- Nothing is sent until you press **Send**, and you can edit every word.
- Handbook only notices your colleague's reply to your note. It ignores your other Slack messages.
- An answer is saved only after the colleague agrees and an admin approves. If either says no, it's deleted.
- An answer from a space stays in that space.

## Agent mode

Agent mode does things in your tools for you: file a Linear issue, open a GitHub issue, post in Slack, write a Notion page or add rows to a Google Sheet. It's available once your admin turns it on.

**Nothing is sent until you approve it**, and it's always sent from your own account.

### First time

Go to **Account → Agent → Your sign-ins** and sign in to each tool with your **work** account. For Google, one sign-in covers Drive, Docs and Sheets. A personal Google account or another Slack workspace is refused.

Handbook puts plain values in a Google Sheet, never formulas, and shares a Google file only with people in your company.

### Using it

1. Choose **Agent** and say what you want in your own words.
2. Handbook shows a card for each action, saying where it goes and what it will send.
3. On each card, choose:

| Button | What it does |
| --- | --- |
| **Approve** | Sends it |
| **Edit** | Change the words yourself |
| **Ask for changes** | Tell Handbook what to change |
| **Cancel** | Nothing is sent |

A card expires after 15 minutes. Your past actions are under **Account → Agent → Recent actions**. If a card says "May have gone through", check the tool before trying again.

## Your account

Under **Account** you can:
- change your name or sign-in email
- link GitHub
- manage what Handbook remembers about you
- manage your Slack connection for Ask a friend
- manage your Agent sign-ins

**What Handbook remembers.** Things you say about yourself, like "I'm in the Bangalore office" or "keep answers short", may be remembered to understand your questions better. You'll see **Remembered · Undo**. Manage them under **Account → Personal memory**.

## Reports

**Reports → New report** sends you a summary by email: **Daily**, **Weekly** or **Monthly**. Say what it should cover and whether it reads the whole company or one space. Past reports are under **Delivered reports**.

## Feedback

Under each answer, press thumbs up or down. If you press down, you can say why. Your name isn't shown to admins.

## Good to know

- Don't paste or upload passwords, keys or sensitive personal data.
- An answer is only as current as the document it came from.
- When there are copies of a document, your admin may choose one. Handbook then answers from that one.
- Handbook doesn't use your company's data to train AI models.
- You can't see a space unless you're a member. Ask its owner to add you.
