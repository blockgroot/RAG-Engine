# CLAUDE.md — constraints

Standing rules for every change. History lives in git. Add a line here only when
a new **constraint** appears.

## 1. What this is

A multi-tenant RAG platform: a company connects Notion, Drive, Slack, Linear and
GitHub; employees get answers from *their* data.

- RAG, not fine-tuning. Facts change; re-ingest.
- One org must never see another's content.
- Prefer pieces that run locally. The goal is a self-hosted image.

## 2. Conventions

- **New capability = new package:** `base.py` + impl + `factory.py` + `__init__.py`.
  Depend on the interface and `build_*()`, never a concrete class.
- **An orchestrator skips `base.py`** (`app/rag/`, `app/ingestion/`, `app/schedulers/`,
  `app/graph/`, `app/insights/`). Do not add one speculatively. `app/agent/` has a
  `base.py` because there is one agent per source.
- **All config** is a frozen dataclass with `from_env()` in `app/config/`, imported
  only through `app/config/settings.py`.
  Nothing else reads the environment. Each factory calls `X.from_env()` itself.
- **All failures** raise `ProviderError` or a subclass (`app/core/exceptions.py`)
  with `cause=` and `raise ... from`.
- `from __future__ import annotations`. Docstrings say why.
- **Bound every external walk and mark truncation.** A partial result that looks
  complete is the failure that matters.
- **`org_id` enters a request in one place:** `app/api/deps.py`, from the signed
  session cookie. Never from client input.
- **Prompts that carry outside text** put `UNTRUSTED_POLICY` before the fence and
  `UNTRUSTED_REMINDER` after it (`app/security/untrusted.py`). The wording is
  `app/security/agents.md`. `tests/test_untrusted_policy.py` fails if a prompt skips it.

## 3. Isolation and access

- `org_id` is on every tenant table. Every read and write filters on it in the
  query, before ranking. The vector index is not the isolation boundary
  (`tests/test_isolation.py`).
- `chunks` has one partition per organization (made and dropped by triggers on
  `organizations`) and row-level security: pooled connections act as
  `handbook_app` and see only the rows of `get_connection(org_id=...)`, and
  none without it. Every `chunks` query passes the org (`all_orgs=True` only for
  cross-tenant background jobs) and still filters on `org_id`, which is also
  what prunes to the partition (`tests/test_chunk_partitions.py`).
- A company's people share its email domain (`organizations.email_domain`, from its first
  admin): an invite or an email change to any other domain is refused
  (`auth/users.assert_company_email`). Exact match; a subdomain is another domain.
- `workspace_id` nests inside `org_id` and is never used alone. `NULL` is org-wide.
  A workspace sees only its own rows, never also the org-wide ones.
  `workspaces/store.py::assert_member` is the membership check. A non-member gets
  **403, never an empty result**.
- **Document access has one predicate** (`security/visibility.py`). Retrieval adds
  `AND (d.doc_is_public OR d.doc_viewers && acl)` in the same `WHERE` as `org_id`,
  on every leg, including charts, chips, digests and the graph walk. Entries are
  **emails**, lowercased. `Viewer.acl()` and `_normalize_viewers` must agree.
- **`Viewer` has three states.** `unrestricted()` is no filter (ingest, eval, CLI).
  A real email is that person. `public_only_viewer()` matches nothing private.
  A signed-in session whose user row cannot be read is public-only, never unrestricted.
- **Capture fails closed.** An ACL-capable provider that reports no sharing indexes
  the document for the connected account only. An already-indexed document whose
  sharing cannot be read keeps the viewers it had. Revocation replaces the set on
  the next listing; it does not union.
- Slack: a public channel is scope-public; a private channel's members are its ACL,
  plus `channel:<id>`. A channel reply is read by its ROOM, so it reads every
  tool as the room (`security/room.py`): company-public, that channel, entries every
  member shares, and `doc:<id>` for each private document EVERY member's ACL opens
  (`visibility.room_documents`, matched by the one predicate). Members are read
  whole (`slack_utils.channel_member_emails`): one unreadable member or more than
  `MAX_ROOM_MEMBERS` leaves the room public-plus-channel, said under the reply. A
  private repo is used only when every member's linked login can open it. The
  thread (or the channel's latest talk) is read live and joins the answer like an
  attached file (GitHub: a fenced CONVERSATION beside its live read, never a
  repository fact). When the routed tool still refuses, the reply answers what
  the thread covers (`pipeline.answer_from_conversation`, named as the
  conversation, never a file) and then gives that tool's refusal word for word
  under "About the rest of your question:" (`slack_events._thread_and_the_rest`).
  Act in a channel drafts from every tool as the room. Access
  is per DOCUMENT (a sheet is one check, never per row). An answer that left out
  something relevant (past the gate) the asker, or in a channel not every member,
  can open says so under it in plain text, naming the tool only
  (`access_notice.partly_withheld_note`, `pipeline._note_withheld`: one embedding and
  one query per answered question); a channel chart says it (`room_cut`). A Slack DM (question or Agent) is open to the whole company only with a
  company-wide Slack connection; with only spaces' connections, only those spaces'
  members (`slack_events._in_a_slack_space`). Linear: a team's membership is its issues' ACL. GitHub: a private repo
  answers only an asker whose linked login can open it. A refusal while a private
  repo was hidden says so (a count, never a name) and links the Account page
  (`access.hidden_note`); a bare "not found" read as a missing repo. A broken GitHub
  connection (`needs_reauth`, a revoked installation) says "GitHub needs to be
  reconnected… ask an admin / the space's owner", never "not found": a question
  naming one of its repos is still routed to GitHub (`repo-named-reconnect`). A GitHub
  CHART counts only repos the viewer may read (`access.visible_repo_names`, on
  `activity_facts.subject`): a private repo's activity is as private as its code.
- A conversation is personal (`conversations.user_id`). There is no answer cache:
  every question is answered fresh. A cache keyed on the scope would serve one person's
  answer to the next asker, so any cache must be re-justified against that.
- **Ask a friend** (`app/askfriend/`): from a refused web-chat turn (`meta.ask_friend`,
  set exactly where a gap is recorded) the asker sends a note about their own
  conversation to ONE member of the chat's scope they picked (never the model), once per
  turn (`conversations.claim_ask_friend`, a conditional UPDATE; released when delivery
  fails). The model DRAFTS the note (`/ask-friend/draft`, first person); the asker sees
  and may edit it, and what they send is their text. The question line is appended by
  code, never written by the model. Slack goes as the ASKER: a DM from their own user
  token (`slack_link`, provider `slack_user`, Handbook's Slack app, user scopes only,
  only into a Slack workspace the company connected; never the bot); without that
  sign-in the panel offers "Connect Slack" or email. Email goes from Handbook with
  Reply-To = the asker. Content the recipient cannot open (a cited document outside
  their `Viewer`, a deleted or unreadable one, an attachment, a live read) needs the
  asker's tick, re-checked on send (`privacy.needs_approval`). Not an Act write.
  A send that went out with no answer back is UNKNOWN, never retried by us: the DM
  carries the ask's key in Slack `metadata` and the DM's latest messages are read
  (`slack_utils.tagged_message_ts`) to settle it; an email timeout after sending stays
  unknown (`EmailOutcomeUnknown`). The record goes `sending` → `sent`/`unknown`; only an
  unknown one may be sent again, and only on the asker's explicit `confirm_resend`.
  A deactivated or bot Slack account is not reachable (`lookup_user_id`).
  A Slack note's REPLY is pushed by Slack (user event `message.im`, no polling of Slack):
  the record keeps the DM (`dm` = `TEAM:CHANNEL`, indexed), the colleague's Slack id and
  the note's `ts`; a message from that colleague, in that DM, after it, within
  `REPLY_WATCH_DAYS` is recorded as `replied_at` + a permalink, NEVER its text
  (`replies.py`). Slack sends every DM of a signed-in person: anything else is dropped on
  arrival, never stored or logged, and a DM the bot is not part of is never answered as a
  question (`slack_events._visible_to_bot`/`_is_bot_dm`, before any receipt is written).
  The asker sees it in the bell until they open it (`/ask-friend/replies`, polled each
  minute on its own so the rest of the bell is not re-run; `/ask-friend/seen`). Email
  replies are not tracked. Disconnecting revokes the token at Slack.
  The colleague's ANSWER may be saved for everyone (`askfriend/answers.py`,
  `ask_friend_answers`): once the colleague's Slack messages ANSWER the question they are
  offered Share / Don't share with the chat's scope (`offer_from_reply`, tried on each of
  their messages until an offer exists: DM and thread messages, read with the asker's
  token; the background model only PICKS which messages answer (`reply_pick.answering`),
  none = no offer; held only until they decide and re-read on Share; Slack mrkdwn made
  readable, `answers._readable`). Reviewers hear only through the Handbook bell, never a
  Slack DM (several admins). An EMAIL note links an answer page
  (`email_reply.py`: the recipient's own session, once per note, no bare link): their answer
  reaches the asker's chat (`reply_text`, the only reply words kept on the turn) and, if
  they share it, goes straight to review. No AI rewrite. Files in the reply (`answer_files.py`) are only
  NAMED until the colleague presses Share; then they are downloaded with the asker's
  token (user scope `files:read`, Slack's file host only, bounded) and read by the upload
  readers, so the approver reviews the text that would be indexed (and may leave the
  files out); an unreadable file keeps its reason and is never indexed. Only that colleague
  agrees (their web session, or a Share click from their own Slack id on the bot's DM),
  and only the admin (company chat) or the space's owner (space chat) approves; each
  step is one conditional UPDATE, an ask lapses after `FRIEND_DAYS`. Only then is it
  indexed (`ingestion.pipeline.index_document`, provider `handbook`, scope-public in the
  chat's scope). Every tool's provider pin admits `handbook` (`pgvector_store`), so
  routing is unchanged and the 0.35 gate still decides. Declined, rejected and removed
  answers lose their text at once; removal deletes the document.
- Notion has no per-page permission API. Say so on the Sources card. A half-enforced
  guarantee that reads as whole is worse than none.
- **Organise duplicates** (users see it as **Cleanup**; code, routes and tables keep `organise`/`duplicate_pairs`) (`app/organise/`): copies are decided by their WORDS (ingest's
  context, question and keyword lines removed), never by embedding cosine (0.94 paired two
  different Atlas docs). Only within one scope, only documents the same people can open;
  a personal document is never considered. A reviewer sees a group only when they can open
  every document in it (others are a count), re-checked on each decision. Answers drop a
  replaced copy only when its KEPT copy is also a candidate (`retrieval._prefer_kept`),
  `duplicate` and `outdated` pairs only (a `contained` pair's other copy may be the larger
  document). The same run also keeps `conflict` (two different documents, any tool or
  sharing, whose sentences match with only their NUMBERS changed; never kept, only
  dismissed, and re-read on the current text so a synced fix hides it) and `outdated`
  (titles equal but for a year or version; or, with no year, `detect.edited_version`:
  similar titles, ≥`SAME_MOSTLY` of EACH one's sentences in the other (a summary is never
  an old version), edited on different days, the older edit shown as old; "Mark outdated"
  keeps the newer one like a copy). A copy needs the same tool AND sharing; a conflict needs
  neither, since nothing is merged; a year-titled old version needs the same tool (a
  series is per tool), one found by its text needs both. Precedence per pair: copy, then outdated, then conflict; a `contained`
  pair with a differing figure is a conflict (keeping the larger never replaces the smaller).
  A conflict or old version with a side already replaced (a copy not kept) is not shown.
  A file leaves its tool only on the reviewer's own "Yes" for THAT file (asked after Keep,
  Mark outdated, on a conflict side they pick, or from Kept; `organise/remove.py`): moved
  to TRASH, never deleted, as the reviewer (their own sign-in: Google `google_cleanup`, or
  Notion `notion_cleanup`, kept only for a Notion workspace the company connected; never
  the read-only sync connection), and only the replaced copy, older version or a
  conflict side they can open, never the kept one. Only after the tool confirms the Trash
  are its rows and chunks deleted (`delete_source_documents`, as sync does); a refusal or
  timeout changes nothing in Handbook. "No" keeps it.
  Possibly outdated (`organise/stale.py`) is ONE file in no pair: unedited `STALE_MONTHS`,
  cited by no answer and held by Handbook for `UNUSED_DAYS`, never age alone. Computed on
  read, never stored; "Still current" hides it `SNOOZE_DAYS` (`organise_still_current`);
  Trash only on the same per-file Yes.
  The OWNER decides first (`organise/owners.py`): an item (copies, an old version, a
  possibly outdated file, a conflict) whose files ALL have one owner (Drive `owners`,
  Notion's creator, from `source_meta`) who is a member of that scope is asked of them
  (`organise_asks`, refreshed weekly; one digest email per owner, a count, never titles);
  owners who differ, no owner (a shared drive), or one who left is the reviewer's. A
  conflict between two owners' files tells EACH about their own file and lines only, and
  who to talk to (`owners._notices`): the other file's title, text, id and link are never
  sent; neither may dismiss or trash it alone (the reviewer decides, also after 14 days). The
  owner acts at `/organise/mine` with the same checks, on files whose ask names them (the
  scope comes from the ask, never the request). After `ESCALATE_DAYS` the reviewer's bell
  counts it too; the reviewer may act at any time. "Remove from Handbook only" forgets a
  file that stays in its tool (`organise_removed`): sync skips it (`pipeline._without_removed`)
  until Undo.
  Turning the switch on makes the company due at the next upkeep.

## 4. Grounding and citations

- Two layers, both stay: the **0.35 cosine gate** refuses without calling the model,
  and the strict prompt refuses when the passages do not answer. Do not raise the
  gate. Do not feed RRF scores or reranker logits into it. Reuse stays at 0.85 (tuned on Jina v3; 0.72 reused
  the full-time passage for "what about part-timers?").
- **Citations** (`app/rag/cite.py`). The model may write `[n]` after a sentence.
  A number is kept only when a document sat at that block. A live read of an
  indexed document is that document, and a GitHub live read uses the address
  the API returned. Attachments and graph facts are not citable. Numbers are
  renumbered per document.
  The link is `documents.source_uri` from sync (Notion page, Drive file, Slack
  thread, Linear issue), http(s) only, never a URL the model wrote.
- The web chat shows **one source as a single line under the answer**. Two or more
  sources keep a gray superscript plus that list (`frontend/components/chat/AnswerText.tsx`).
  The `cited` list is stored on the turn and sent again when that chat is opened.
  So is the chart (`conversation_turns.chart`), as drawn: a snapshot, not a spec,
  so a reopened chart never disagrees with the answer beside it.
  So is who answered (`conversation_turns.meta`: source, agent, tools, files, live
  reads, model, a passage COUNT), written by the `done` event; never the passages.
  Slack strips the markers. The web draws a chart with ECharts
  (`frontend/components/charts/`: `toOption.ts` is pure and checked by
  `npm run check:charts`; ECharts loads only when a chart is on screen). Which
  shapes a chart may take is `registry.shapes_for` (time axis? how many
  breakdowns?), one rule for activity and tables; a new shape is added there,
  in `toOption.ts` and in `app/chartrender`. A Slack chart is uploaded as a PNG
  (`app/chartrender/`, needs `files:write`); without the scope or on a render
  failure the numbers are written as text under the caption. Under it, "Open interactive
  chart" re-asks the QUESTION in the web app (never the numbers), as the clicker; a channel's
  link opens its space and names the channel. The leading bot mention is not part of a question.
- A REFUSED message (at the gate or by the prompt) is checked ONCE by the model for
  conversation ("hi", "what can you do?"; `rag.small_talk`, chat and Slack): the model's own short reply, from a prompt
  holding only what Handbook is and the scope's tool names (never content; links stripped),
  labelled "Handbook", no gap, no Ask a friend. A fact of any kind, or any doubt, keeps the
  refusal. No word list and no canned text.
- An answer with no `MODE:` tag is audited like Mode A/B (only C skips). A figure in an
  answer that no passage or the question holds (`security/numbers.py`, digits only, no
  model call) is logged (`answer.unbacked_figures`, a count, never the text); with
  `RAG_AUDIT_CHECK_FIGURES` (off until measured) it is also audited with the audit off.
- Audit and moderation judge the answer with the markers removed. The audit sees
  every passage of a cited document and every uncitable block, plus the rest up to
  `AUDIT_EXTRA_CHARS` (`pipeline.audit_contexts`), never a cut cited passage.
- A link in an answer survives only if it appeared verbatim in the text the model
  was shown (`security/links.py`).

## 5. Gotchas

Each of these shipped a real bug. The fix is the rule.

**Retrieval.** A store fake must accept `viewer=`. `Viewer.acl()` lowercases every
entry. `doc_viewers && '{}'` is false, which is what makes public-only work.
`Viewer(email=None)` is unrestricted; do not conflate it with public-only.
A tool the question NAMES decides routing: one named tool is routed there;
several are probed among themselves and the connected answer reads exactly those,
never a tool the asker did not mention. The probe's own pick that refuses is asked
once more on the best OTHER tool that cleared the gate, the rest searched beside it,
never the refusing tool again (`routing.refusal_retry`; chat and Slack). A question that
types a cell of ONE tool's sheet rows (`rows_naming`) is routed to that tool when it
cleared the gate ("rows-named", run beside the probe; retried like a probe pick): a
sheet embeds only its columns, so a person's name lost to Slack by 0.03. One word of a
longer title (numbers aside) does not NAME a page ("by employee" is not "Employee
Referral Policy"; `resolve.title_match`). Adjacent markers citing one document
collapse to one. The bot's own Slack
traffic is not indexed. Query-norm max edit distance is 1, and the normalized
string is never the web-search query.
The follow-up rewrite names what a reference points to, never a figure or claim from an
earlier answer (it may be wrong, and the rewrite is the trusted QUESTION): a figure the asker
never typed means the question is used as typed, never a second call
(`pipeline._rewrite_question`; earlier answers are clipped to `REWRITE_ANSWER_CHARS`), and it adds no detail the asker did not ask about ("in Keka"
narrowed "who approves it?" to the section that does not name the approvers). A question
naming its own subject is a new topic, unchanged.

**Model.** The grounded prompt's `MODE:` tag must be at the start of the reply or
the audit never runs. Do not move CONTEXT or QUESTION earlier in that prompt.
Background work has no endpoint of its own: the main endpoint and key, with
`LLM_BACKGROUND_MODEL` (Claude Haiku in production), or the company's own key when it has one. Interactive calls
are never throttled; background work keeps `LLM_RESERVE_RPM` free. A 429 is the
quota, not a blip. Do not name the routing wrapper in `build_aux_llm_provider`'s
docstring; a test reads that source.
With `LLM_STRUCTURED_REPLIES` (off until measured) the chart spec is asked through one
forced tool (`llm/structured.generate_json`), so the JSON comes back whole; a model without tools falls back to text once per process,
and a 429 or timeout is raised, never re-asked as text.
The SDK's own retries stay off (`max_retries=0`; the embedder keeps one): they waited out
429s on a shared thread. Every request is paced inside the provider (`_pace`), not by callers.
Reasoning stays OFF on every call, or the lowest effort a model accepts when it
cannot be off (`routed.py` per-vendor extras; a model that names another "off" form
in its 400 gets that). A call's `max_tokens` is sized to its whole reply plus the
prose a model may write before JSON, never to the bare fields: the cap is a ceiling,
not a cost, and a reply cut at it (`llm.truncated`) is a silent wrong answer (charts
and the question check were cut at 200). Raise the cap where it is set; no retry
loop hides it.

**Sync.** Every sync path takes an explicit provider. Disconnect uses
`sources.factory.INDEXED_PROVIDERS`, not a hand-kept list. A Slack listing deletes
only what it could have listed. Drive and GitHub 404 means "not found or not
accessible", never "deleted". A connector that needs a folder, channel or team list must
show its picker before anything is configured (`autosync.SCOPE_KEYS`; Linear's
sign-in grants every team, so its teams are picked in Handbook). `last_sync_at` is stamped on attempt.
`needs_reauth` rows are not retried. Only a definitive refusal sets it: a refresh that
failed on the network, a 429 or a 5xx is retried (`credentials._transient`), one refresh per
connection at a time (advisory lock). A host that cannot refresh must not flag the
tenant's token (`ConfigurationError` re-raises).
Google and Slack (sync, sign-in and Agent mode) use the company's OWN app (`auth/org_apps.py`),
else `.env`'s; hosted leaves `.env`'s unset, so there the own app is required. Saving an app
flags that provider's connections for reconnect: a token belongs to the app that issued it.
A company's Slack app calls `/slack/events/<app_key>` and `/slack/interactivity/<app_key>`;
the key only picks the signing secret, and a request is acted on only for a Slack team
connected to that company (the company holds that secret, so it could sign anything).

**SQL and jobs.** `WHERE id IN (SELECT … SKIP LOCKED LIMIT n)` does not bound an
UPDATE; use a CTE. Cap requeue attempts. Requeue only DEAD work: a job whose process stopped beating
`alive_at` (a live instance's job ran twice), a scheduler run claimed over 30 minutes ago.
Every pooled connection has `statement_timeout`; a long job raises it, never removes it. `ALTER TABLE … ADD COLUMN` follows that
table's `CREATE TABLE` in `schema.sql`. Partial unique indexes where `NULL` means
org-wide. `python -m app.db.migrate` does nothing; call `apply_schema()`.
`register_vector` runs once per physical connection. Every process calls `close_pool()`.
Embeddings are `halfvec(1024)`: bind a query vector with `_to_db_vector` or cast it
`::halfvec`, never `::vector` (the HNSW index is skipped). Every pooled connection sets
`hnsw.iterative_scan = strict_order`: tenants share one index, and without it a tenant's
search returned 3.9 of 10 rows at 1.1M vectors.

**Charts.** Numbers come from SQL over stored rows (`activity_facts`, or a
document table in `doc_tables`/`doc_table_rows`). The model never emits a number,
an axis or a date: it fills in a spec, and code validates it twice (resolver and
store) and refuses rather than corrects. Metric fragments must not contain `{`,
`%` or `;`. Only our own identifiers are spliced into SQL (`registry.DIMENSIONS`,
attribute keys matching `fields.KEY_RE` — normalized at write, checked again at
read — and table column keys `c0`…); every value, including a filter the asker
typed, is resolved against real rows and bound. Facts keep every SIMPLE field a
source returned (`insights/fields.py`: no bodies, ids, links, timestamps or
emails; ≤40 keys) and the chartable set is DISCOVERED per scope and viewer
(`insights/attr_catalog.py`); `registry.ATTRS` is display hints only, never a
list of what may be charted. Chat and Slack pass a
spec through `resolve.spec_to_dict`, never a hand-built dict (that dropped `focus`).
Charts are built in Chart mode (chat sends `mode: "chart"`; Slack: a question
the question check reads as "visual", an ask to SEE a chart), and for a question
(web or Slack) the check reads as "count" when a chart fits AND is narrowed by a filter or
focus from the question (`count-chart`, its values also written under it; an
unnarrowed chart answers a broader question); otherwise Ask answers as before.
The check reads the WHOLE question: "count" is a number counted or added up over
many records, never a single value a document states ("how much is the referral
bonus?" was drawn as a chart in Slack when "count" meant Chart mode there). Slack passes the
asker's `Viewer` into routing. A DM charts what they can open: the probed scope
first, then (on a chart refusal) up to `MAX_DM_CHART_SCOPES` of their other
scopes, and the reply names the scope that answered; a chart ask in a
CHANNEL charts any connector as the channel's ROOM (`security.room`: only what
every member can open), asked with the channel named (`_naming_channel`) so "this
channel" still means it; `channel_tag` no longer pins it. Chart mode answers with a chart or a
refusal, never a document answer. Ask runs the chart classifier only for a "count":
its question check (`resolve.classify_route`) decides a live GitHub read, `needs_live`
and `chart_ask` ("visual" gets the Chart-mode hint, "count" a SQL count or, when no
chart fits, the Turn on Chart button).
**No word list decides intent anywhere in charts**: the model reads the question
and code verifies what it can (a quote is in the question, a value has rows, a type
came from the source). Which connector a chart uses is decided the same way,
not by a list of product names: a word that belongs to only one metric's own
label or unit ("files", "pages", "commits"), or a subject, person, or document
title that exists on only one connector in this scope. Drive and Notion share
`doc_changed`, so the provider on the query is what keeps their rows apart —
a pick the question does not match is moved to the metric it does match, and
a shared kind the question does not distinguish is refused rather than drawn.
A connector the question NAMES ("the Google doc") is `AskIntent.source`, kept only
when its `source_words` quote is in the question; then no other connector's
table is drawn, and the retry, the live read and the paragraph read all stay on
that connector. A table pick is never swapped for an activity metric, and is
drawn across connectors when the question has a word of that table's labels or names
its page; a pick nothing in the question supports is refused, naming the documents.
Two figures from two tables ("target vs achieved") are `ChartSpec.versus`: each side
is SQL over its own table, joined on each side's names column, the second table
re-fetched with the viewer at run time, never summed into one measure. The chart
prompt offers `tables.MAX_OFFERED` tables, at most `PER_DOCUMENT` per document
first, only the first `FULL_DETAIL` with their values (the rest headers only).
A breakdown asked beside a period that the chart cannot draw is refused, also on
a read page's Period column.
The model is shown every value of a small category column (up to
`extract.CATEGORY_SAMPLES`). With no column
from the model, a column the question names by its header is the breakdown, not the
date column; a column of which the question types exactly ONE value, undrawn and
unfiltered, is filtered on it (`resolve._typed_values`); two values are a comparison.
A breakdown asked for in words the model matched to no column (its quote is not the
period's) is refused with the columns, never drawn on a date axis alone. A chart question
is offered `tables.MAX_OFFERED` (10) tables: at 6 the leads sheet ranked 7th. A date breakdown stays the axis wherever its
column sits (`parse_pick` swapped Closed x Region and refused). Copies of one sheet (title
equal but for a file extension, same columns and rows) are offered once
(`tables.distinct`); two copies pushed the leads sheet out of the six. The chart reply cap
(`resolve.MAX_TOKENS`) fits the whole JSON object: at 200 it was cut off and refused. A table's time axis is a DATE column, never
a series; a period the asker did not ask for (`period`/`period_words` not in the
question) is the default grain. A table filter may keep several values (a tuple,
`= ANY`, each value matched to real rows); kept values are drawn one series each. A
filter header the table lacks is the ONE column whose complete samples hold every value
(`tables._holding`); "A, B" written as one string is split only when the whole is no
value and every part is.
Format parsers (₹/lakh/k/%) and API enums are not intent.
`ModelChoice.charts` marks the catalogued models that build charts.
The prompt says what `actor` and `subject` ARE in each tool (Linear: assignee,
team; `registry.ACTOR_LABELS`/`SUBJECT_LABELS`); bare keys sent "by team" to
Linear's `project` field. An empty value is named in the tool's terms
(`BLANK_ACTOR`: a Linear issue with no assignee is "Unassigned"), never blamed
on indexing. The prompt also lists the REAL subject and person names with activity
(`store.scope_names`, viewer-filtered, top 15): a focus is one of them, and
"our team" names nothing. A Chart-mode reply that is not a chart is badged
"Charts", never "No answer found"; an upload's table reports `attachment`.
A trend with fewer than `MIN_TREND_BUCKETS` periods on its drawn axis steps to a
finer period and says so; activity in one period only is said plainly.
"Done vs remaining" is the derived `progress` dimension (Open/Closed from the
source's state type; `registry.DERIVED_DIMENSIONS`, fixed SQL, kept apart from
the bare-column `DIMENSIONS`). In a TABLE, a time scale IS a breakdown by its
date column; a line with no breakdown uses the table's only date column.
Every chart says what its numbers ARE (`insights/describe.py`): a title naming
the measure ("Total Salary by Team", "Files created or edited: number of
different people"), the unit from the column header's bracket or the cells'
symbol written against the number ("₹130 lakh"; `withUnit` mirrors
`format_value`), and an `explain` line on what each bar/point is and over which
rows. Built from the measure, header, unit, breakdown and period, never copy.
A filter on `subject` (one channel/repo/team) is a focus in the wrong slot:
moved to `focus`, never refused. Refusals name fields by `dim_label`, never keys.
The asker's time range ("over the last year") is `spec.days`, kept only when the
model's `range_words` quote is in the question, capped at `MAX_RANGE_DAYS`, and
said in the title. On a TABLE the named month, year or day is `range_period` ("2026-11"), a filter on the date column under the same quote check (`resolve._table_range`); a period outside that column's stored range is refused with the range and the offered tables that hold it, never drawn empty. An empty chart is never stepped to a finer period (that
shrank the window). An empty GitHub pull-request chart asks GitHub why
(`_github_pull_diagnosis`: no "Pull requests: Read" vs none exist), naming no repo.
A GitHub chart reads GitHub when it is ASKED (`github_facts.refresh_for_chart`:
reused within `chart_refresh_minutes`, waits `chart_refresh_wait_seconds`, then
answers from what is stored and says so); counting stays SQL over stored rows.
GitHub facts are saved row by row (one refused row never drops a sync). Charts
read `chart_max_commits` per repo; `max_commits` sizes the live Ask prompt only.
A breakdown beyond the two a chart draws is named as left out
(`left_out_words`, kept only when the quote is in the question), never dropped silently.
A breakdown is kept only when asked for: the model quotes the words that asked
(`breakdown_words`) and the quote must be in the question, or the breakdown's own
label from the data must be; otherwise it is dropped (`resolve._honour_breakdown`).
Document tables are offered by reciprocal-rank fusion of the document's
similarity and the any-word keyword match Ask uses, on the chunk text or the
title (`tables.document_similarity`); the gate never removes one (a table-heavy
page embeds as numbers). A one-time data fix goes
in `schema.sql` behind a `schema_marks` row, never as a bare UPDATE.
A refused chart is recorded with `agent = insights` for us and never grouped
into a gap topic an admin sees; a reply in
`routing.NOT_CHART_GAPS` (wanted words, model can't chart, Chart mode off) is
neither. Chart-mode starters come from the scope's metrics and discovered fields
and its document tables (columns + page title), never page copy
(`GET /chat/chart-starters`): only a metric with recorded facts, every source
before any repeats, each naming a chart type (never "donut") that its form allows
and no earlier starter used, so the list shows what Chart mode draws.
"Open"/"closed" on a state filter is a GROUP of real states (not finished / finished),
`query.AnyOf`, compiled to `= ANY(...)` and still bound; an exact state wins first.
"Finished" is the SOURCE's own state type (`attrs.state_type`, `store.state_types`),
never a list of state names; with no types, "open" is refused naming the real states.
The prompt maps the asker's wording to the two tokens; code matches no word lists.
A document table is exactly as visible as its document: offered only through the
visibility predicate, re-checked at run time, and never offered without a viewer.
Document tables are filled by dataset adapters (`doctables/base.py`); each
adapter replaces only its own `origin`. Every adapter runs INLINE at ingest
(`ingestion.pipeline._store_tables`); there is no figures queue or tick. The text
adapter built with no model uses the background model after `wait_for_background_slot`;
one built with a model is interactive (Chart mode, uploads). The reader lists FACTS (measure, unit,
period, items, value, quote) over the WHOLE page, section by section; code builds
one table per measure, unit, breakdown and period grain (`facts_to_tables`), never
the model, so two measures are never added. Ingest reads a page
whose prose has at least three numbers that are not years; an interactive read
needs two. No list of currencies, units or measure words decides what is read
or kept: the reader and its checks are positional (number, label, column name),
in any language. Number PARSING (₹/lakh/k/%) is format, not intent. A page read with no
series is marked `done` in `doc_text_queue` (now only a read marker). The sentence reader
asks for 8000 tokens, because a reasoning model spends a 1500 cap before the
JSON is finished; a reply cut off at the cap raises, never stored as an empty table. A figure read from prose is kept
only when its quote is in the document, every cell is in that quote, and the
cells bind (`text_adapter._bind_group`): each label to its own figure (one
sentence, one convention: labels after or before their figures; a tie keeps
only rows both readings bind; a label every row of the sentence shares is
context), and, when the column's name is written in the quote, the figure to
it (the nearest number column's name before it; after an intervening figure, no
word of five or more letters between other than labels, column names and the
word right after a figure). A column name need NOT be in the sentence at all:
requiring it dropped most real paragraphs. A label may sit before its sentence
("In January, … . Plant A manufactured 2,400 units"): kept only when it is the
latest value of its column opening a sentence earlier in that paragraph
(`_context_label`), and a period opening the quote with no other value of its
column in it is context for every figure there. A year is four bare digits
("1,900 units" is a figure). A unit word after a figure ("420 kg") is moved to
the column name when the column shares it, else onto the row's measure label,
never summed across units. A percentage column (its cells' `%`) is averaged by default and a sum of it is refused (`tables._default_measure`). A reply that is not valid JSON keeps every complete fact
(`salvage_facts`); one with none is `UnreadableReply`, retried by later syncs
(`MAX_UNREADABLE_READS`), never "no figures"; `store.figure_health` counts it
for us, not for admins. A table chart with no breakdown uses the table's first
column; the asker's period word makes that column the axis and a column the
question names by its header the series (`resolve._table_period_axis`). A 429 at ingest leaves the document unchecked so a
later sync's backfill reads it. A figure another measure governs is dropped,
never repaired; the chart says "taken from text", and a dropped row is named
so a partial series is not presented as complete. Chart mode, when nothing
stored is chartable, reads the page the asker NAMED live, then the sentences of
at most two pages whose text matches, BEFORE any "no table" refusal. A page
whose sentences yield no series is said so, and an activity chart is not drawn
in its place. `DOCTABLES_TEXT_ENABLED` is on by default; off, only Chart mode reads prose.
A sync skips unchanged documents, so `documents.tables_checked_at` marks what the
adapters have read; `backfill_tables` re-fetches a bounded batch of unchecked
ones per sync (tables only, no re-embedding) and a failed fetch stays unchecked.
A table in an UPLOADED file hangs off `doc_tables.attachment_id` (never a
document) and is its uploader's, in that chat: offered and re-checked only with
`doctables.store.UploadScope` (conversation + user from the session), never by
`list_tables`, and it cascades with the attachment. Tables are read at upload
with no AI and never fail the upload; a table-less upload is read for figures
once, in Chart mode (`figures_read_at`). Workbooks are read by ONE reader
(`attachments.extract.xlsx_sheets`) for both the prompt text and the rows.
A Notion `table` renders as a pipe table with a header separator (first row =
header); bare "a | b" rows were never found by the table reader. An inline
database (`child_database`) renders as a table of its rows' properties under its
title (`_database_lines`, ≤1000 rows, either Notion API), never skipped.
A workbook (a Google Sheet, exported as .xlsx, or an .xlsx in Drive or uploaded) is
read through ONE reader (`doctables.extract.workbook_tables`): EVERY tab; tabs with
the same header are one table with a `Tab` column, so a total spans them in one SQL
count, never figures a model adds up. A Sheet too big to export as .xlsx falls back to
its first tab, said on the chart. A page whose first chunk is a sheet description
(`extract.DESCRIPTION_LEAD`) is never read for prose figures.
A table offered for a chart or an answer that holds a cell the question TYPES
(`store.typed_cells`, through the cell index) comes first and is labelled so; a date
column shows its first and last day. A question that types a sheet's cell or names
its column header reaches the table form even when the model's check said no
(`routing._names_a_sheet`, SQL beside the check). In the form a filter on a value the
named column lacks moves to the ONE column holding it; a name or a period the table
does not hold is STATED in the passage (`_Absent`), never answered as 0 or dropped.
A filter whose value is also a word of the table's own headers ("Applied" beside
"Applied Via") is worked out BOTH ways, labelled (`table_answers._broader`): the
word may name what the sheet holds, not a stage. The form QUOTES every person, company or item the question names (`named`, kept only
when the quote is in the question); one that no cell of the offered tables holds as
whole words (`store.holds_words`) drops every figure and the passage says so: a figure
worked out without them is not about them. A typed part of ONE stored value
("Maplepeak") filters on that value. A chart's typed filter also comes from the
cells the index found (`TableRef.typed`), not only a column's twelve samples. Code completes the form: a cell the question types (`store.typed_cells`) is added to a
query that does not use its column (`_with_typed`; a header word is left to the both-ways
rule); a filter that is the model's reading (a value the asker never typed, or a word of
the headers) is worked out as the whole and then `NARROWER` its part (`_broader`), and
the answer prompt then states both (`_READINGS_RULE`, only when that pair is present); a typed value
several columns hold ("LinkedIn" in Applied Via and Also Applied Via (O)) is ONE filter, on the column
whose header the question names most of (`_best_named`; none on a tie, never onto a column another
filter holds), in answers and charts alike; a month in `named` is a period, never an absent name; the ONE column the question names by its header's words or their
longer forms is the breakdown (`_named_breakdown`); `of_these` narrows the rows outside a
ratio, never ignored. The form lists `FORM_FULL_DETAIL` tables with values, the rest by
header. A chart filters a date column to a named month, year or day
(`store.period_span`), and the column stays the time axis. `distinct` counts different values ("how many companies") and lists them; `rows`
lists records; a date filter is a period bound in SQL (`store.DateSpan`). A row lookup
counts each typed value per table first (`MAX_LOOKUP_ROWS`): a name that is a group in
one tab still names its row in another. A counted Ask answer states its total.
A Sheet embeds a description of its columns, never its figures. Ask reads a ROW
only when the question types one of its cells (`doctables.store.rows_naming`: whole
words, a value naming at most `MAX_LOOKUP_ROWS` rows of its table, real tables only,
the document predicate; found by the question's whole-word phrases through the
`doc_table_rows_cells_lower` index, never a scan of the org's rows), as a passage scored by the better of its document's cosine and
its own text's (embedded then, with the question's model): both real cosines, so the gate
holds (a sheet's column description scored 0.342 against "who closed L-1076?"). A sheet's
description says its category values are a SAMPLE of how many, or a missing name reads
as absent. A named row always enters the RERANK pool: fusion rewards a chunk every
sub-question finds again, and a row comes from one leg (the reranker still decides). A worked figure keeps its document's cosine.
With `DOCTABLES_ANSWERS_ENABLED` (off by default), a question Ask's check flags as
`table` (a total, share, highest, named people compared, an overview; a follow-up is
checked with the question it continues, `resolve.with_earlier`) is worked out by `insights/table_answers.py`: the
model fills a FORM (table, operation, columns, values), code checks every name and
value against the real table, SQL computes, and the result is a passage of the
sheet that retrieval never ranks out (re-checked for the viewer). A form that does
not fit is dropped and Ask answers as before, and so is a query the model itself marks
as not the figure asked (`is_the_figure_asked`: a headcount for revenue); a ratio that narrows nothing is
dropped, never 100%. Off, the question check's prompt is unchanged. An unparseable
cell is absent from a sum, never zero. A trend draws every period from "measured since"
(or the window, if later) to now, a quiet one at zero; never a period before the
data begins, which is unknown, not zero (`insights_agent._fill_gaps`). `points: null` means the panel failed; `[]`
means it ran and was empty. There is no `space` dimension. A protected metric
(`min_group_count`, `owners_only`, `series_by`) admits no split/filter/measure.

**Runtime.** Import heavy libraries inside functions. Chunking uses the heuristic
counter, not the BGE tokenizer. `CHUNK_MAX_CHARS=4000`. Contextualizing sends
`INGEST_CONTEXTUAL_BATCH_SIZE` chunks per call and reuses a chunk's stored prefix
(`chunk_contexts`, by `contextualize.chunk_key`); ingest reads them BEFORE the upsert,
which replaces the document row, and carries the matching ones over. A document of fewer than
`INGEST_CONTEXTUAL_MIN_CHUNKS` chunks is not contextualized. Deferred enrich is handed only the documents ingest left missing a context
(`IngestResult.context_external_ids`, plus `context_pending`) and re-embeds only when it gained a
prefix ingest did not already embed with. A re-synced chunk keeps its injection score when its stored row is exactly what it
builds and the same guard model scored it (`pipeline._reused_scores`); only changed chunks go to the guard. The browser calls this
origin at `/api`; Next rewrites to FastAPI. Do not point `NEXT_PUBLIC_API_BASE_URL`
at Render. Supabase uses the
session pooler (5432).

**Act (writes).** Users see it as **Agent mode** (chat chip "Agent", Account → Agent,
Admin › Actions; Slack `agent …`, old `act …` still works); code, routes and tables
keep `act`. `app/actions/` and its own routes; Ask, Chart, sync and
the Slack bot import nothing from it. **Every write goes through an MCP server an
admin added** (`actions/mcp*.py`; the five connectors are presets in
`mcp_presets.py`); there are no hand-written per-tool actions. A connector's tools,
when FIRST listed, start with every read on as a lookup and its everyday writes
(`Preset.defaults`) on as writes, never a destructive one (`mcp_store.default_modes`);
a later refresh keeps the admin's choice. The admin sets each to off, read ("lookup": runs while drafting, no card) or
write (a card). Nothing is blocked by Handbook: the admin decides ("Turn all on"
turns on everything). A destructive tool is decided by its NAME (`mcp_store.destructive`;
MCP's `destructiveHint` also marks ordinary saves such as Linear's `save_issue`): it is
labelled, and its card says it cannot be undone.
A read must be marked read-only by the server or the preset, and a tool whose
schema changed is off again (hash). Each person signs in to each server with their
own account (`user_connections`, provider `mcp:<id>`), never a shared or admin key
for writes; a server that cannot register Handbook signs in through an app made for it
(`Preset.client`: Handbook's GitHub App; the company's OWN Slack app and Google OAuth
client, `auth/org_apps.py`), whose secret is never stored on the server row. GitHub signs in through the GitHub App, which holds
Issues: write only, so GitHub itself refuses code, pulls and merges; every
installation token for READING stays minted read-only (`mint_installation_token`).
An account must be the company's: checked after sign-in (`account_check`: Linear's
workspace id is a connected one, Google's email is the person's) or on each write's
target (`target_check(org, tool, args)`: a GitHub repo in a company installation), or
company content leaves the company. Every preset is the vendor's own server: Slack is
`mcp.slack.com`, which admits only internal or Marketplace apps (a company's own app,
made in its workspace and not distributed, is internal; the admin turns MCP on under the
app's Agents), and Google is its Drive, Docs and Sheets servers, one group, one sign-in.
Every company sets up its own Slack and Google app first; there is no Handbook-run
fallback. Slack posts with the person's USER token (never the bot's), signed in with every
scope Slack's server supports (`mcp_presets.SLACK_SCOPES`, also the manifest's user scopes):
Slack lists only the tools the granted scopes allow, and the admin decides, not the scopes. Google uses
`drive.file` + `documents` + `spreadsheets` (no restricted scope). Google's Sheets server
has no RAW switch, so cells are plain values only: its formula tool and a batch update
carrying a `formulaValue` are refused; a file is shared only with a company member, never
a public link or a Chat space (`mcp_presets._google_target`). The vendors' tools take
ids, so a target the asker names is found by a lookup read the admin turned on. The model only fills in tool forms (at most
`loop.MAX_ACTIONS` per request, each its own card, checked and approved on its
own; a refused one never stops the rest and is said): a write runs only from
`confirm`, by the person who proposed it, before `expires_at`, with the STORED
payload (`payload_hash` compared, `store.claim` is the one conditional UPDATE), and
every outcome is recorded in `actions`. Only a request asked INSIDE Slack is answered
by the bot there. The asker may edit a pending draft's words, never its target
(`Action.edit`): the edit replaces the stored payload under the same guards as
`claim`, counts as their own words, and keeps the sources and exposure (the tick is
asked again). "Ask for changes" (`service.revise`) is the same edit written by the
model from their instruction: the draft is fenced as data, and a link or @-mention
survives only if the draft they saw or their instruction had it. Every value that is
not drafted text (a target, an id, an assignee) must be in the asker's own words, in
what a read returned in this request, or one of the schema's own allowed values;
never from a passage. Drafted text keeps links and @-mentions only if the asker or a
source wrote them. What a tool returns is untrusted text and a private source. The
audience of an MCP write is unknown, so private content always needs the tick.
Drafting is one tool loop, paused at each write (`loop._agent_loop`): a drafted
call stays unanswered until its card is decided, then is answered with what really
happened (the link, the tool's error, "the user cancelled") and the same conversation
goes on (`continue_run`, `act_runs`). No field the model must remember to fill
decides what happens next; cancelling every card ends the request. Company content
is read only through the loop's read tool (`prompts.SEARCH`), for words quoted
from the request (`content_words`); a request in the asker's own words reads
nothing. It is found by Ask's own reading (`api.actions.ask_search`:
Ask's routing on the words naming the content, then that agent's
`retrieve_passages`, or GitHub's live `read_evidence` over the repos the asker
can open), never a search of Act's own. Several tools the words name are each
read, interleaved so each gets its share; the graph plan, when on, is built
once and used as the chat uses it. Asked inside a Slack channel thread, that thread
is read live (`slack_thread.thread_context`), never a search of the channel. Every
passage shown to the model is a source for `exposure.assess`: private content
never goes somewhere public (refused in code and by a CHECK), and a wider or
unknown audience needs the stored tick. A timeout after sending is `unknown`,
never retried. Every address must be public https. Nothing runs unattended.
From Slack only a message that ASKS for an action proposes: a model check whose
quote of the asking words must be in the message, only where that surface is on,
or `act …` (`slack_act.slack_request`); a failed check is a question; a DM drafts as
the person, a channel drafts from every tool as its ROOM (like a channel reply,
`slack_act.surface_viewer`; approved in the web app, the room as last read), and
its card is ephemeral. Each Slack surface has its own admin switch.
Whether a company uses Act is its admins' switch (`policy.act_on`, the `act`
row), never an env var; reading it fails closed. In a space it also takes the
owner's own `act` row (`act_on(org, ws)`): on until the owner turns it off. The owner
may also switch off a tool or a whole server for their space (`policy.space_off`, rows
`mcp:<server>[:<tool>]`); only "off" rows count, checked when offering and at confirm.
In a space, a connector's tools exist only if that connector is connected IN that space
(`Preset.source`, `policy.space_sources`). Only a preset can be added (`AddServer.preset`);
there is no server by address, so every server has its account and target checks.
A space only narrows; company-wide use follows the company switch alone. Admins see switches only,
never what a person drafted or sent.

**Gaps.** What people could not get answered reaches the person who can fix it,
grouped by meaning (`feedback/topics.py`): company-wide topics the admin, a
space's topics its OWNER only (a non-member gets 403). Embeddings only pick
candidate topics (paraphrases and different subjects overlap in cosine); the
background model names the same one or none, and code keeps only a number it
offered, else a new topic. Grouping runs in the background when they open the
bell or the page, never on the answer path: ONE call per scope for all its new questions, each
offered only its own close topics and earlier new questions (`topics._group_scope`), counted in
the company's `AUX_DAILY_CALLS`. Counts are distinct
people, never names. Chart refusals and figure failures are ours, never shown.

**Durability.** A Slack question is a `pending` receipt (its text kept only until answered)
beaten by its answering process; a dead one is re-answered within 30 minutes, at most 3 tries
(`slack_events.replay_lost_questions`). A question makes at most `REQUEST_MAX_MODEL_CALLS` model
requests. The Notion webhook token is a deployment secret, stored encrypted, never logged; the
first one kept wins.

**Rate limits.** Token buckets (`app/ratelimit/`), in Redis when `REDIS_URL` is
set, else per process. Which buckets a request takes is `security/rate_limit.py`
only: every router a person calls takes `limit_request`; a question (chat, Agent,
charts, Slack) takes the person's AND the company's bucket in
one step; sending an email takes `limit_email`. Slack, webhooks and the
MCP host are not limited. Chat answers being written at once are places
(`take_place`, leased so a dead server's free themselves): a person's own cap is
refused at once, the shared cap waits. Every refusal is logged with the limit's
name, never the question or an IP. A limiter fault lets the request through.
Redis (Valkey, `maxmemory-policy volatile-lru`) holds rate limits and each company's own
model row with its key still ENCRYPTED (`llm/org_model._row`, `llmkey:<org>`,
`ORG_KEY_CACHE_SECONDS`), never a plain key; every key we write has a TTL. The database stays
the source of truth: every write to that row clears the copy (`credentials._forget_cached`),
a Redis fault reads the database (and pauses Redis 30 s), and `OrgModel.version` hashes the
ciphertext, since the upsert keeps `created_at`.
AI usage is limited in two layers (`security/ai_spend.py`), as Anthropic, LiteLLM and
Kong do: TOKENS a minute per model (`AI_TOKEN_LIMITS`: input and output apart, person and
company, each model its own buckets keyed by its listed id) and DOLLARS a day, one wallet
whichever model answers (the models differ 20x in price). Every paid call is charged where
it is made (`OpenAICompatProvider`, never per caller) to whoever `charge_to` names, set
where the model is chosen (inside the answering stream); a question is checked against
the model the asker picked (`limit_question(session, model)`, None = the default) and
refused once any of its buckets is empty, so one request may overdraw. A model missing
from `AI_PRICES` is not charged; one missing from `AI_TOKEN_LIMITS` has no token limit.
The ring beside the model menu (`GET /chat/usage`, `rate_limit.usage`, `RateLimiter.levels`,
read only) shows the tightest DAILY budget as a share left, never dollars.
The picker offers Claude Haiku 5.5 only (`catalog.CLAUDE_MODELS`), shown as the default even
with nothing else to pick; every model a person can pick must be priced
(`test_production_offers_claude_haiku_only`).
Background work runs on the main endpoint with `LLM_BACKGROUND_MODEL` (Claude Haiku), never pickable
and never charged to the asker (`billing="background"`, `ai_spend.BACKGROUND`). A company with its OWN
key (Admin > Model) has its background work done on its admin's default model and key
(`llm/background.py`): the company is named where the work is done (`for_company(org_id)`), never
guessed, since the provider is shared by every company; still `billing="background"`. On its own
key Handbook restricts NOTHING: no `AUX_DAILY_CALLS` cap, no wait for our key's minute window and not
counted in it (`org_model.has_own_model`, `OpenAICompatProvider(paced=False)`); only its admin's
limits apply. Our cap and pacing protect our key only (the pilot; the release ships no model of ours). A company gets
`AUX_DAILY_CALLS` (500) background calls a rolling day (`llm/aux_budget.py`, a limiter
bucket). Past it, ingest leaves the work for a later sync (`documents.context_pending`,
taken up by the next enrich, `PENDING_PER_SYNC`; figures stay unchecked, a page is read
whole or not at all) and a question skips its extra steps. The audit is counted, never skipped.
An answer on the company's OWN key (Admin > Model) is never checked against or charged to our budgets: only the token limits its admin sets (`org_ai_limits`, `ai_spend.admin_buckets`; 0 = none), decided by `ai_spend.billing_of` for the check and the client's `billing` for the charge (the save-time test too). The company's key LISTS every chat model on the key's OWN list (`org_model.list_provider_models`: one request, no tokens, also proves the key; saving again with a blank key refreshes it; a provider with no list gets one short test per typed id), and the admin turns on which are offered (`offered`; `org_model._models_of` is the one filter the menu, `offers()` and routing read, so an off model is usable in no mode). The menu holds at most `org_model.MAX_OFFERED` (20) company models: a save of more is refused and `_models_of` reads no more, so "Turn on all" on a 400-model key never fills the menu. A list of at most `ALL_ON_UP_TO` starts all on, a longer one all off; a refresh on the same provider keeps the choice and a new model starts off. The chat menu is Handbook's section, then Company's, one line per model, searching past 8. No model is test-answered per mode: a 400 naming tools or the model says "pick another model" when it is used.

**Also hold.** The answer prompt sees the last `MEMORY_ANSWER_TURNS` (2) turns, after CONTEXT, fenced, never evidence, old markers removed; an earlier ANSWER is shown only while every document it cited is readable, in scope and unchanged, else the question alone (`pipeline._shown_turns`). The running summary (read only by the follow-up rewrite) folds `memory.base.FOLD_EVERY` (3) turns per background call; turns waiting for it are returned verbatim by `get_context`, never dropped. In a space, Ask's question check also answers "about the whole collection?" (`scope_intent.OVERVIEW_RULE`, only there, so the check is unchanged elsewhere); the pipeline reuses that verdict only for the same text in the same request (`scope_intent_for`, opened by the web chat and Slack), else asks its own check as before. The same check (`rag/check_memo.py`) also writes the follow-up rewrite (web chat, from the conversation the rewrite would read, `prompts.rewrite_rules` word for word, held to the rewrite's bar and figure guard), the split into sub-questions (only a question that looks compound as typed, `decompose.looks_compound`) and the asker's new personal facts (`personal.FACT_RULES`, saved through `parse_facts`), each asked only when that request would use it and reused only for exactly the text it was written for; anything missing or unusable is asked by its own call as before. Reusing the last turn (its passages, or its answer reshaped for "shorter" / "as a table", `rag/reshape.py`) re-checks first that every source is still the asker's to read, in scope, and not re-synced since; any doubt searches fresh. A reshape adds no fact, link or citation the old answer lacked. GitHub embeds nothing. A live read runs after the gate, at most two
items, and withholds the indexed copy only on not-found or permission. The "live" chip is shown only for a
live read the answer cites (`api/chat_stream.py::_shown_live`). Personal
memory is written only from the asker's own question, is never evidence, and is
web chat only. A confirmed email change keeps the old address as an alias.
`GOOGLE_GROUPS_ENABLED` stays off unless the connecting account is a Workspace
admin; a missing optional scope must not fail the Drive connect. Indexed reports
describe current content, never a diff. `sync_requested_at` is a flag, not a queue.
A table that only grows (tokens, drafts, sync jobs, reports, questions) gets a rule in `jobs/retention.py`, run by `run_upkeep`: bounded per pass, never the company's data, and it keeps each connection's latest job and each schedule's latest report.
An upload's bytes and text live only in Cloudinary: with no keys uploads are off (503,
attach button hidden, `attachments.store.uploads_enabled`), never kept in Postgres.
Removing an attachment is idempotent (`deleted: false` for one already gone,
never a 404) and answers on the row delete; the object-store purge runs after
the response. Every deleted attachment row queues its stored files by trigger
(`storage_deletions`, cascades included); upkeep retries them. Never sweep a storage folder:
another environment's files would look orphaned. The injection guard logs questions and never refuses them. A scrubbed-to-empty
input stays empty.

**Identifiers leaving.** Aadhaar, Virtual ID, PAN, card, mobile, IFSC and UPI values
never reach an outside service in readable form (`app/privacy`): found by format and
check digit only, replaced with `<KIND_n>`. Both LLM factories return a
`MaskingLLMProvider`, which restores the reply and tool-call arguments before any caller
sees them (only placeholders that call issued, exact match, also JSON-escaped as
`\u003cPHONE_1\u003e`, which Gemini writes in tool arguments; an invented one is removed).
A new outbound client (embedder, reranker, guard) calls `privacy.redact`. A detector
failure blocks the send, never sends unmasked. Bank account numbers and order ids are not
masked: no format tells them apart. `MASK_IDENTIFIERS=false` is the kill switch.

## 6. Where things live

```
app/config/          the only env reads
app/api/             org_id enters here (deps.py)
app/rag/             query path, cite.py, the 0.35 gate
app/security/        visibility predicate, untrusted text, link provenance
app/sources/         Notion, Drive, Slack, Linear
app/githublive/      GitHub, live, no vectors
app/agent/           per-source agents and routing
app/insights/        charts: registry, query grammar, document-table picks
app/doctables/       tables inside documents, kept as typed rows for charts
app/graph/           knowledge graph
app/livetools/       live re-reads
app/actions/         Act: approved writes into connected tools
app/privacy/         identifiers masked before text leaves (LLM, search, guard)
app/memory/          chats and personal facts
app/jobs/            ingest queue and automatic sync
app/db/schema.sql    tables
ARCHITECTURE.md      how a request moves through the system
```

