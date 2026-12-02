# Ask a friend: save the colleague's answer for everyone

**Date:** 1 Dec 2026 · **Builds on:** `2026-12-01-ask-a-friend-replies-design.md`

## Problem

Ask a friend gets one person an answer Handbook did not have. The next person who asks
the same thing hits the same refusal and asks the same colleague again. The colleague's
answer should become something Handbook can answer from, without making a document for
every question and without anyone but an admin (or a space's owner) deciding what is
indexed.

## Decisions

- **The friend's own words, nothing added.** The entry is the question plus the
  colleague's reply as they wrote it (the asker may trim it). No AI rewrite: a rewrite
  could add a fact nobody approved. Short is fine; a two-line answer is a valid entry.
- **Nothing is automatic.** An entry exists only when every person in the chain chose it:
  the colleague replied → the asker suggests it → the colleague agrees to share →
  the admin (company chat) or the space's owner (space chat) approves.
- **The colleague must agree.** Their reply was a private DM.
- **Admins keep the say on what is indexed.** They can edit the text before approving
  (the entry then says it was edited), reject it, or remove an approved one later.

## Flow

**Update: files in the reply.** A file attached to the colleague's reply is named in
the offer (Slack DM and `/answers/<id>`) but not downloaded until they press Share.
Then it is fetched with the asker's token (user scope `files:read`, `files.slack.com`
only, the upload byte cap, at most 3 files, 100k characters each) and read by the same
readers as chat uploads (PDF, Word, Excel, CSV, text). The approver sees each file's
size read and a preview, or why it could not be read, and may leave the files out.
Approved, the readable files are indexed in the answer's document, each named. A
file-only reply is an answer. Declined, rejected and removed answers lose their files.
People who connected Slack before `files:read` was added reconnect to share files.


**Update (1 Dec, later): the colleague is offered first.** The moment their Slack reply
is noticed (`replies.record_replies` → `answers.offer_from_reply`), Handbook reads it
(DM and threads, the asker's token) and the bot DMs them Share / Don't share with the
chat's scope ("everyone in the company" / "everyone in the X space"); their bell shows
the same. The text is held only until they decide and is re-read when they press Share,
so lines added after the offer are included. The asker's own "Save the answer for
everyone" (step 2 below) remains for email only; a turn still has one suggestion.

**Update (2 Dec): only messages that answer.** The background model picks which of the
colleague's messages answer the question (`reply_pick`, numbers only; the text stays
theirs). None = no offer, and the DM stays watched (7 days) so a later answer is
offered. A model failure keeps every message (two people still read it). Reviewers are
told in the Handbook bell only, never a Slack DM (a company may have many admins). An
answer that cites only saved answers is labelled "Colleague answer", not the routed tool.

**Update (2 Dec): email answered in Handbook.** The asker no longer pastes anything. The
email carries **Answer in Handbook** (`/reply/<conversation>/<turn>`, `email_reply.py`):
only the recipient, signed in, within `FRIEND_DAYS`, once. The answer is kept on the turn
(`reply_text`) and shown in the asker's chat and bell; "Send and share" creates the answer
already `awaiting_review` (writing it there for everyone is the colleague's agreement);
the reviewers' bell shows it. A plain email reply still goes only to the asker's inbox.


1. The colleague replied (Slack, noticed as today) or the note went by email.
2. In the chat, under "X replied", the asker clicks **Save the answer for everyone**.
   For a Slack reply Handbook reads the colleague's messages after the note, in that DM
   and in threads (the note's own and up to four under later messages), with the
   asker's own Slack sign-in (at most 20 messages, 4000 characters), and fills
   the box; for email the asker pastes the answer. The asker checks it and sends it.
3. The colleague is asked to agree:
   - by a Slack DM from the Handbook bot with **Share** / **Don't share** buttons, when
     the bot can reach them, and
   - always by a bell item linking to `/answers/<id>`, which shows the text with the same
     two buttons (email-only colleagues, or no bot in their Slack).
   "Don't share" deletes the stored text.
4. The approver sees it on its own page, **Colleague answers** (`/admin/answers`, in the
   admin menu; a space's at `/workspaces/<id>/answers`, linked from the space page for its
   owner), with a bell item while any wait. The same page lists every live answer (with
   its files' full text) to remove later. **Approve** (text
   editable) or **Reject**. If an approved answer in the same scope is already very
   close (cosine ≥ 0.85, the reuse threshold), the card says so and Approve can
   replace it.
5. Approved → indexed at once as one document, provider `handbook`, in the chat's scope
   (`workspace_id` of the chat, `NULL` = company-wide), public within that scope. Title =
   the question; body = question, answer and the files' text. No "answered by" line: once
   approved it is answered directly (who answered stays on the review page).

## Who may do what (sessions)

No new sign-in. Each step uses a channel we already trust; the suggestion is a row whose
status moves forward with conditional UPDATEs, so people act days apart and a double
click never indexes twice.

| Step | Who | How identity is known | Check |
|---|---|---|---|
| Suggest | asker | web session (`deps.py`) | the turn is theirs, has `ask_friend_sent` |
| Agree (web) | colleague | web session | `friend_id` = session user |
| Agree (Slack) | colleague | Slack-signed interactivity payload | team → org (`_org_for_team`); clicker's Slack id and team = the ones stored on the row |
| Approve / reject / remove | admin or space owner | web session + role | `require_admin` / `require_workspace_owner`; row's scope = the page's |

No magic links: a forwarded email must not be able to share an answer.

```
awaiting_friend → awaiting_review → approved → removed
        ↘ declined          ↘ rejected
```

- `awaiting_friend` lapses after 14 days (read as expired; the asker may not resuggest
  that turn: one suggestion per turn).
- Declined, rejected and removed rows lose their text immediately and are purged after
  90 days (`jobs/retention.py`). Approved rows stay: they are company data.

## How answers are found

Every agent pins its search to one tool (`source_provider`). Approved answers belong to
no tool, so the pin admits `handbook` beside the routed tool in the store's three
provider filters (vector, keyword, restricted match). Routing is unchanged: whichever
tool the question goes to, the answer competes on cosine and passes the same 0.35 gate.
A company with no connections routes to the unpinned default agent, which already sees
it. Citations: no link (an answer has no outside page); labelled "Handbook answer".

## Not in this version

- The asker hearing back when it is approved.
- The colleague asking for removal later (the admin removes it).
- An answers browser for everyone (answers show up as citations).
