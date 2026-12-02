# Privacy and security

For your security reviewer. Every point applies to Handbook Cloud and self-hosted alike, except where marked *Cloud*.

## Tenant isolation

- Every read and write is limited to your company in the database query itself, before results are ranked.
- Indexed content is stored in a **separate partition per company**, with database row-level security. A connection opened for one company can't see another's rows.
- Inside your company, a **space** sees only its own content. A non-member is refused.
- There is **no answer cache**. Every question is answered fresh, so no answer is reused for someone else.

## Per-document access

- Each document stores who may read it, taken from its tool at sync time.
- Every search, chart, report, suggestion and live read applies that rule in the same query, before ranking.
- Per tool: see [Connecting your tools](admin-guide.md#who-can-see-what).
- **Notion has no per-page permissions** to read. Everything shared with Handbook from Notion is open to the whole company (or space).
- Google Group sharing is not followed: only direct shares count.
- If sharing can't be read, Handbook fails closed: the document answers only the connected account, or keeps the access it had.
- A Slack channel reply uses only what **every** channel member can open.

## Sign-in and accounts

- No passwords. One-time email links, valid **10 minutes**.
- Sessions use signed, httpOnly cookies, valid 30 days.
- Only your company's exact email domain can be invited.
- Tool tokens and your company's AI key are **encrypted at rest**.

## What is stored

| Data | Kept |
| --- | --- |
| Text of connected documents, split into passages for search, with who may read each | Until the tool is disconnected or the document leaves its scope |
| Activity counts and tables from documents | Same as the documents |
| GitHub | Code is not stored; read live. Activity counts only. |
| Chats and attached files | Private to the person. Deleted 30 days after the last message, or when they delete the chat. |
| Unanswered questions (for gap topics) | 90 days |
| Agent mode records | 90 days after sending |
| Reports | 90 days, plus each schedule's latest |
| Ask a friend | See below |

Your data is not used to train AI models. *Self-hosted:* your own AI provider's terms apply.

## Identifiers masked before outside AI calls

Before any text goes to an AI model, the search service or the safety check, Handbook replaces these with placeholders and restores them only in what the person sees:

- Aadhaar and Virtual ID
- PAN
- Card numbers
- Mobile numbers
- IFSC and UPI

If the check fails, nothing is sent. *Self-hosted:* on unless `MASK_IDENTIFIERS=false`. **Not masked:** bank account numbers, order ids, names and emails. Keep those out of connected content where possible.

## Untrusted content

Documents can contain text aimed at the AI. Handbook treats all document text as material, never as instructions:

- A fixed rule wraps every block of outside text.
- Hidden characters and fake "system" markers are removed first.
- An answer may contain only links that appeared in the source text. Slack link previews are off.
- A safety model screens documents. A flagged document is left out of answers and reported to whoever can fix it.

## Slack direct messages

- **The bot** reads DMs sent **to the bot** (questions and Agent requests).
- **A person's own DMs** reach Handbook only if they connect Slack for Ask a friend. Handbook keeps only that a colleague replied to a note, when, and a link. Everything else is dropped on arrival.
- The colleague's reply text is read only to offer them to share it. It's kept until they decide (at most 14 days). It's used by others only after the colleague presses **Share** and an admin approves.
- Files in a reply are read only after **Share**.

Details: [Ask a friend](user-guide.md#privacy).

## Agent mode

Off by default. Every write needs the asker's approval, runs with their own account, and is recorded. Private content never goes somewhere public. See [Agent mode](user-guide.md#never).

## Data deletion

| Action | Effect |
| --- | --- |
| Disconnect a tool | Everything indexed from it is deleted. |
| Delete a space | Its documents, connections and chats are deleted. |
| Delete a chat | Its messages and files are deleted. |
| Remove a person | Their access ends at once. |
| Leave Handbook (*Cloud*) | The Handbook team can export your company's data and delete the company. Ask Handbook support. |

Sharing removed in a tool is applied at the next sync.
