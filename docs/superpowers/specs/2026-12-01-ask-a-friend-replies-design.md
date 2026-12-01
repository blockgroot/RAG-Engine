# Ask a friend: send as the asker, notice the reply

Date: 1 Dec 2026 · Branch: `feat/ask-friend-replies` · Builds on `2026-11-20-ask-a-friend-design.md`

## Why

The first version posted from the Handbook bot and did not track replies. The asker wants the
question to come from them, and to hear back in Handbook the moment the colleague answers.

## Decisions (user, 1 Dec 2026)

1. An asker who has not connected Slack is asked to connect it once; email stays available.
2. The asker sees the note before it goes (it is sent in their name) and may edit it.
3. Only the reply to the asker's question is watched. Slack pushes it; there is no cron.
4. Replies are watched for 7 days.

## Flow

1. "Ask a friend" → pick a colleague → `POST /ask-friend/check` says whether Slack is
   `ready`, needs `connect`, the colleague is `absent`, or Slack is `off` here.
2. "Connect Slack" opens Handbook's Slack app sign-in in a new tab (user scopes
   `chat:write,im:write,im:history,users:read,users:read.email`). It shares
   `/auth/slack/callback`, told apart by the state's provider `slack_user`, and is refused
   unless the Slack team is one the company connected. Coming back to the chat re-checks.
3. "Write message" → `POST /ask-friend/draft`: the asker's model writes a first-person note
   (charged like a question). The asker edits it; the question is shown below, fixed.
4. "Send" → `POST /ask-friend/send` with the note. Slack: DM from the asker's token, tagged with
   the ask's key; the record keeps `dm` (`TEAM:CHANNEL`), `to_slack`, `after` (the note's ts).
5. The colleague replies. Slack sends `message.im` (user event) to `/slack/events`. If the DM is
   watched and the message is from the colleague, after the note, within 7 days, Handbook stores
   `replied_at` and a permalink (asker's token). Nothing else is kept; the text never is.
6. The bell polls `GET /ask-friend/replies` each minute while the tab is visible (and on return to
   it): "Priya replied to your question · View in Slack". Opening or dismissing it calls
   `POST /ask-friend/seen`. The chat turn shows "Priya replied on Slack · View in Slack".

## Safety

- Every DM of a signed-in asker reaches us; all but the reply are dropped on arrival.
- A DM between people is never answered as a question: answered only when Slack delivered it for
  the bot's installation, or the bot's own DM with the sender is that channel (`_is_bot_dm`,
  successes cached). Decided before any receipt is written.
- Disconnecting (Account page) revokes the token at Slack, so the DMs stop.
- The Slack app manifest gains user scope `im:history` and user event `message.im`
  (hosted `connector_apps.py` and self-host `slack-manifest.yml`, kept equal by a test).
