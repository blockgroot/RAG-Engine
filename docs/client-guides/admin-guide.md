# Handbook admin guide

This guide helps you set up Handbook for your company. There's nothing to install. You connect your company's tools, choose what Handbook should read, and invite your people.

When you're done, share the [user guide](user-guide.md) with everyone.

## 1. Create your company

1. On the Handbook website, press **Set up your company**. Enter your company name and work email, then press **Request access**.
2. You'll get an email once your company is approved. Sign in with your work email. You're now the company's admin.

Only people with your company's email address can join.

## 2. Add a second admin

Go to **People → Invite someone** and invite a colleague, then make them an admin. Keep at least two admins, so someone can always manage Handbook.

## 3. Connect Google and Slack

Google Drive and Slack connect through your company's own Google and Slack accounts. Go to **Sources → Your company's apps**.

- **Google:** press **Set up** on the Google card. Handbook shows each step and the values to copy into your Google account, including six Google services to turn on (three of them let Agent mode work in Drive, Docs and Sheets). It takes about 10 minutes. When you're done, the card says **Ready**.
- **Slack:** press **Set up** on the Slack card, then **Create the Slack app**. Slack opens with everything filled in. Choose your workspace, create the app, and copy the three keys Slack shows back into Handbook. It takes about 5 minutes. When you're done, the card says **Ready**. Keep the app inside your workspace (don't turn on **Manage Distribution** in Slack): Agent mode needs that.

You'll need a Google Workspace account and permission to add apps to your Slack workspace.

## 4. Choose what Handbook reads

On **Sources**, press **Connect** on each tool you use, then choose what Handbook should read:

| Tool | What you choose |
| --- | --- |
| **Google Drive** | One folder. Handbook reads the documents, PDFs and spreadsheets inside it. |
| **Slack** | The channels. For a private channel, first type `/invite @Handbook` in it. |
| **Notion** | The pages to share with Handbook |
| **Linear** | The teams |
| **GitHub** | The repositories |

You can change your choice any time with **Change folder**, **Change channels** or **Change teams** on each tool.

The first read takes a few minutes. After that, Handbook keeps up with changes on its own. Press **Update** on a tool to refresh it straight away. **Disconnect** removes everything Handbook read from that tool.

### Before you choose

- Pick content that's fine for the people who can already open it. Leave out salaries, HR files, health records and passwords.
- Handbook follows each tool's sharing: people only get answers from files and channels they can already open.
- Notion is different: every Notion page you share with Handbook can be used to answer anyone in the company. Share only pages everyone may read, or connect Notion inside a [space](#spaces).

## 5. Try it

Before inviting everyone, ask a few questions you know the answers to, and check each answer and its source. Mention `@Handbook` in a Slack channel, and send it a direct message.

## 6. Invite your people

Go to **People → Invite someone** and enter each person's work email. Use the same email they use in Slack and Google Drive. Start with a small group, then invite everyone.

To remove someone, press **Remove** next to their name on **People**.

## Spaces

A space is a private area for a team, with its own members, tools and chats. Only its members can see it.

Anyone can create one with **Spaces → New space**. The space's owner invites members and connects the space's own tools.

## Agent mode

Agent mode lets people ask Handbook to do things in their tools, such as file an issue or post a message. Nothing is sent until the person approves it. It's off until you turn it on.

1. Go to **Actions** and turn on **Agent mode for your company**.
2. Add the tools people should use. **Slack** and **Google Workspace** (Drive, Docs and Sheets, one sign-in) work through the apps you set up in step 3.
3. Turn on the actions you want for each tool. Also turn on the actions that find things (for Google, **search files**) as read-only, so people can name a file or a channel.

People sign in to each tool with their own account the first time they use it, and everything goes out under that account. Handbook never writes a formula into a Sheet, and shares a Google file only with people in your company.

## Your AI model

Handbook comes with an AI model ready to use. If your company has its own AI provider account, you can add it under **Model** so people can choose those models too.

## The bell

The bell shows things that need your attention:

- a tool that needs reconnecting: press **Reconnect** on it in **Sources**
- topics people couldn't get answers about: add the missing document, or connect the tool where it lives
- shared answers waiting for your approval (see [Ask a friend](#ask-a-friend))
- documents to tidy up (see [Cleanup](#cleanup))

## Ask a friend

When Handbook can't answer a question, the employee can press **Ask a friend** and send the question to a colleague who might know, by Slack or email. There's nothing to turn on: it works once Slack is connected (step 3). Without Slack, people can still ask by email.

If the colleague's answer is useful for everyone, they can choose to share it. Shared answers come to you first, so nothing is added to Handbook without your approval.

### Approving shared answers

The bell tells you when an answer is waiting. Open **Suggestions** to read it.

- **Add to Handbook**: Handbook starts using it to answer the next person who asks. You can edit it first.
- **Reject**: it's not used, and it's deleted.
- **Remove from Handbook**: stops using an answer you added earlier.

Answers shared inside a space go to that space's owner instead of you.

## Cleanup

Cleanup finds messy documents in Google Drive and Notion, so people get the right answer. It's off until you turn it on: go to **Cleanup** and switch on **Checked weekly**.

Each week Handbook checks your documents and lists what it finds:

| Tab | What it shows | What you can do |
| --- | --- | --- |
| **Copies** | The same document saved more than once | **Keep selected copy**. Answers then use only that one. Or **Not the same document**. |
| **Conflicts** | Two documents giving different figures, like "21 days" and "25 days" | Fix the wrong one in its tool, remove it, or press **Not a conflict** |
| **Old versions** | An older and a newer edition of a document, with the changed words highlighted | **Mark outdated**: answers use the newer one. Or **Still current**. |
| **Possibly outdated** | A single document nobody has edited for a year or used in an answer for 90 days | **Still current** hides it for a year. Or **Move to Trash**. |
| **Kept** | What you decided in the last 30 days | Move any replaced copy to Trash |

Good to know:

- Copies and old versions are only matched within one tool: Drive with Drive, Notion with Notion. Conflicts can be found across both.
- You only see documents you can open yourself. Personal files are never checked.
- A space's owner reviews their own space. They can turn Cleanup off for their space.

### Moving files to Trash

Handbook never deletes anything on its own. After you decide, it asks **Move to Trash?** for each file:

- **Yes:** the file goes to Google Drive or Notion Trash, as you. You can restore it from there for 30 days.
- **No:** the file stays in its tool. You can still move it later from **Kept**.

The first time, press **Connect Google Drive** or **Connect Notion** and sign in with your own account. Drive and Notion decide what you're allowed to move. In Notion, share the pages Handbook may move when you sign in.

## If something isn't working

| Problem | What to do |
| --- | --- |
| A sign-in email doesn't arrive | Check the spam folder |
| A tool says it needs reconnecting | Press **Reconnect** on it in **Sources** |
| The Slack bot doesn't answer in a channel | Type `/invite @Handbook` in the channel, and check the channel is chosen under **Sources** |
| Someone gets "You don't have a Handbook account yet" in Slack | Invite the email they use in Slack |
| A new document isn't found | Wait a few minutes or press **Update**, and check it's inside what you chose |
| Cleanup can't move a file to Trash | You may not have permission to move it. Remove it in Drive or Notion yourself, or ask the file's owner. |

For anything else, contact Handbook support.
