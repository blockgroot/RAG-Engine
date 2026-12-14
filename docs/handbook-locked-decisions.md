# Handbook: Locked Decisions

**1. Pilot model:** [#67](https://github.com/blockgroot/RAG-Engine/pull/67) · [#68](https://github.com/blockgroot/RAG-Engine/pull/68)

- We give one default model, Claude Haiku 5.5. An admin can add the company's own key.
- Budget: $3.30 a day for the company and $0.50 a day per person, so a $100 a month credit covers 30 people.

**2. Production model:** [#30](https://github.com/blockgroot/RAG-Engine/pull/30) · [#69](https://github.com/blockgroot/RAG-Engine/pull/69)

- Each company adds its own AI key and pays its provider directly.
- Only the company admin's own limits apply.
- Each person can also add their own key (Account › Your own model):
  - **No rate limits:** Handbook's and the company's limits don't apply. The person pays for it.
  - **Choice of model:** a person can use a model the admin didn't add.
  - Only that person can pick it. Their key is stored encrypted, and personal ID numbers are still hidden before text is sent.

**3. Ask a friend:** [#75](https://github.com/blockgroot/RAG-Engine/pull/75) · [#78](https://github.com/blockgroot/RAG-Engine/pull/78) · [#79](https://github.com/blockgroot/RAG-Engine/pull/79)

- The asker picks one colleague. The note goes from the asker's own Slack account, because people answer colleagues, not bots.
- An answer is saved for everyone only after the colleague agrees and an admin or space owner approves.

**4. Rate limits:** [#65](https://github.com/blockgroot/RAG-Engine/pull/65)

- Each person: 10 questions a minute and 2 answers at once.
- Each company: 3 questions a minute per member, at least 30.
- Ask a friend: 20 notes a day per person.

**5. Slack and Google:** [#64](https://github.com/blockgroot/RAG-Engine/pull/64)

- Each company connects through its own Slack and Google app.
- **Why not our shared Google app:** it is in Google's testing mode.
  - We have to add every person to it as a test user before they can connect, one by one.
  - Every connection expires after 7 days, and the person has to connect again.
  - Leaving testing mode needs Google's paid security audit every year, because the app reads Drive.
- **Why not our shared Slack app:** without Slack Marketplace approval, it can read message history only about once a minute in another company's workspace, so a sync takes far too long.
- A company's own app has none of these problems.

**6. Organise duplicates (new branch):** [#80](https://github.com/blockgroot/RAG-Engine/pull/80) (still open)

- Once a week, Handbook finds copies of the same document and the reviewer picks which copy stays. It is off until an admin turns it on.
- **It compares only documents in the same tool, the same company or space, and shared with the same people.** Keeping one copy and archiving the other happens inside that tool (Drive moves the old copy to an `Archive` folder; in Notion the owner archives it). A Drive file and a Notion page can't be merged into one, and if they are shared with different people, archiving one would take content away from someone. A pair that doesn't meet this is shown as "related", never as a copy.
- **Only Notion and Drive.** These hold documents a person writes and keeps, so two copies are a real mess to clean up.
- **Not Slack, Linear or GitHub:**
  - **Slack:** a thread is a conversation that happened. Two similar threads are two separate discussions, not copies to merge.
  - **Linear:** each issue is its own piece of work with its own status and assignee. Archiving one would lose work being tracked.
  - **GitHub:** Handbook reads it live and stores none of its content, so there is nothing to compare.

**7. Personal ID numbers hidden:** [#57](https://github.com/blockgroot/RAG-Engine/pull/57)
- Before any text goes to an AI provider or another outside service, Handbook hides Aadhaar, Virtual ID, PAN, card, mobile, IFSC and UPI numbers.
- Each number is replaced with a label such as `<PAN_1>`, and the real value is put back in the reply.
- If the check fails, nothing is sent.
- **Bank account numbers are not hidden.** We find a number by its format and its check digit, and a bank account number has no fixed format. It looks the same as an order ID, an invoice number or any other long number. Hiding it would also hide those, and answers about orders and invoices would break.

## Agent mode uses each vendor's own MCP server (2026-12-14)

- **Slack and Google too:** Slack's `mcp.slack.com` and Google's Drive, Docs and Sheets MCP servers. Handbook runs no MCP server of its own.
- **Why now:** Slack's server admits only internal or Marketplace apps, and every company now uses its own Slack app, which is internal. Google's servers became generally available on 24 Nov 2026.
- **What we keep on our side:** each person signs in with their own account, checked to be the company's; no formula is written into a Sheet; a Google file is shared only with a company member.
- **No custom servers:** an admin adds only the five connectors (Notion, Linear, GitHub, Slack, Google Workspace). A server added by its address had no check that the account signing in is the company's, so company content could leave the company.
