# Troubleshooting and FAQ

> For Handbook Cloud and self-hosted alike. *Cloud* marks Cloud-only steps; self-hosted admins also see [If something does not connect](../../deploy/selfhost/docs/CONNECTORS.md#if-something-does-not-connect).

## Signing in

| Problem | Fix |
| --- | --- |
| Sign-in link didn't arrive | Check spam. Admins: add Handbook's sender as trusted. |
| Link doesn't work | It works once and expires after 10 minutes. Ask for a new one. |
| "No account for …" | Ask an admin to invite that email. |
| "Only @*domain* addresses can join this company" | Invites must use your company's exact domain. No personal addresses or subdomains. |

## Slack bot

| Problem | Fix |
| --- | --- |
| Bot doesn't reply at all | In Slack's app settings, **Event Subscriptions** must say **Verified**. Press **Retry**. *Cloud:* the Slack app card in **Sources** says **Ready**. |
| Bot doesn't reply in a channel | Type `/invite @Handbook` in the channel. |
| "You don't have a Handbook account yet" | Invite the email that person uses in Slack. |
| "This channel isn't connected to Handbook yet" | Add the channel under **Sources → Slack → Change channels**, or ask in a DM. |
| "Slack is connected to Handbook only in spaces you're not in" | Ask in the web app, or connect Slack company-wide. |
| Channel answer left something out | A channel reply uses only what every member can open. Ask in a DM. |
| Chart comes as text, not an image | The Slack app lacks the bot scope `files:write`. Add it under **OAuth & Permissions** and reinstall. |

## Tools and syncing

| Problem | Fix |
| --- | --- |
| Bell: "*Tool* needs reconnecting" | **Sources → Reconnect** on that card. |
| GitHub "needs to be reconnected" | An admin (or the space's owner) reconnects GitHub. |
| Private Slack channel missing from the picker, or "Invite the bot" | Type `/invite @Handbook` in it, then reopen the picker. |
| A new document isn't found | Wait a few minutes, or press **Update** on the card. Check it's inside the chosen folder, channels, pages or teams. |
| Connect for Drive or Slack says set up the app first | *Cloud:* an admin sets up the company's app under **Sources → Your company's apps**. Self-hosted: its keys go in `.env`. |
| Google: "redirect_uri_mismatch" | Copy both addresses again from Handbook. Google can take a few minutes. |
| Google: **Internal** is greyed out | Use an account in your company's Google Workspace. |
| Google: "… API has not been used in project" | Enable that API, wait a few minutes, try again. |

## Answers

| Problem | Fix |
| --- | --- |
| "No answer found" | Rephrase, name the tool, try **Deep**, or use [Ask a friend](user-guide.md#ask-a-friend). |
| "…hasn't been shared with you" | Ask the document's owner for access in its tool, then ask again. |
| No answers about a private GitHub repo | **Account → Link GitHub**, with an account that can open the repo. |
| Answer is out of date | The document is. Thumbs down → **Out of date**, and tell its owner. |
| "You've reached today's AI limit" | Wait; it refills through the day. The ring says when. |

## Charts

| Problem | Fix |
| --- | --- |
| Chart refused | Handbook never guesses a number. Read the reason, then name the measure, breakdown or table more exactly. |
| "Turn off Chart" | Chart mode only draws charts. Turn it off for a written answer. |
| A breakdown was left out | A chart draws at most two breakdowns. |
| Model "May not support charts" | Charts use the default model. |

## Ask a friend

| Problem | Fix |
| --- | --- |
| No reply notification | Only Slack replies are noticed, for 7 days. Admins: the Slack app needs `im:history`, `files:read` and the user event `message.im` (see [Connecting your tools](admin-guide.md#slack-app-created-before-1-december-2026)). |
| Slack can't be chosen | "Not in your Slack" or "Slack isn't connected here". Send by email. |
| "Connect your Slack first" | Press **connect Slack** in the panel, then come back. |
| "We couldn't confirm the message reached …" | Ask the colleague before **Send again anyway**. |
| Colleague didn't get Share / Don't share | They can use the bell → **Review** in the web app. |
| "Expired: nobody agreed in time" | The colleague has 14 days to decide. |
| A file "won't be added" | Handbook couldn't read it. The reason is shown. |

## Agent mode

| Problem | Fix |
| --- | --- |
| No Agent mode | An admin turns it on under **Actions**. A space's owner may have turned it off. |
| "Your admin hasn't added any tools" | An admin adds tools under **Actions → Tools**. |
| Sign-in refused | Use your work account in your company's workspace. |
| "Expired. Ask again for a fresh card." | Cards last 15 minutes. |
| "May have gone through" | Check the tool before trying again. |

## FAQ

**Can admins read my chats?** No. Chats are private to you.

**Does Handbook learn from our data?** No. Your data is not used to train AI models. Self-hosted: your AI provider's terms apply.

**Can Handbook show me something I can't open?** No. It follows each tool's sharing. Notion is the exception: see [Connecting your tools](admin-guide.md#who-can-see-what).

**Why can't I see a space?** You're not a member. Ask its owner.

**Does Handbook answer from GitHub code?** Yes, read live, for repos you can open.
