-- Handbook database schema (Postgres + pgvector). Multi-tenant: every tenant
-- table carries org_id (tests/test_isolation.py). Idempotent: it reruns on
-- every deploy (`apply_schema()`), so everything is CREATE ... IF NOT EXISTS.
-- A later column goes in as `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` right
-- after its table's CREATE; a one-time data fix goes behind a `schema_marks` row.
--
-- The embedding dimension (1024) must match the embedding model and
-- DatabaseSettings.embedding_dim. Embeddings are `halfvec` (half the table, a
-- third of the HNSW index); bind or cast a query vector as halfvec too, or the
-- index is skipped.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Tenants. Everything else hangs off an organization.
-- `email_domain` ("syvora.com") comes from the first admin's address; invites
-- and email changes must use it (auth/users.assert_company_email).
-- `memory_enabled`: personal memory (user_memory, below) on for the company.
CREATE TABLE IF NOT EXISTS organizations (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name           TEXT NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    email_domain   TEXT,
    memory_enabled BOOLEAN NOT NULL DEFAULT TRUE
);
-- When "Organise duplicates" last started for the company (app/organise/):
-- the weekly claim, one conditional UPDATE. NULL = never.
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS organise_ran_at TIMESTAMPTZ;

-- Application users. A NULL org_id user is never issued a session. `role`
-- gates admin-only endpoints. `display_name` is what the person asked to be
-- called; NULL until they say (a name guessed from the email was often wrong).
CREATE TABLE IF NOT EXISTS users (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email               TEXT NOT NULL UNIQUE,
    org_id              UUID REFERENCES organizations (id) ON DELETE CASCADE,
    role                TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('admin', 'member')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    sessions_revoked_at TIMESTAMPTZ,
    display_name        TEXT,
    memory_enabled      BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_users_org ON users (org_id);

-- Spaces (sub-workspaces) nest inside their org: every row still carries
-- org_id. created_by/invited_by are ON DELETE SET NULL because org delete
-- cascades to users and workspaces in no fixed order.
CREATE TABLE IF NOT EXISTS workspaces (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id     UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    created_by UUID REFERENCES users (id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_workspaces_org ON workspaces (org_id);

-- Space membership. Same-org membership is enforced in app/workspaces/.
-- owner = can invite and connect sources; member = can ask.
CREATE TABLE IF NOT EXISTS workspace_members (
    workspace_id UUID NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    user_id      UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    role         TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'member')),
    invited_by   UUID REFERENCES users (id) ON DELETE SET NULL,
    joined_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_workspace_members_user ON workspace_members (user_id);

-- Source documents (one policy file / page / upload). Org-scoped;
-- workspace_id NULL = org-wide, else that space. Never query workspace_id
-- alone; always with org_id (app/rag/scope.py).
--
-- Sync state (`source_external_id`, `source_last_modified`) is per
-- `source_provider`: otherwise a Google sync would see every Notion page as
-- removed. `tags` is a generic filter (`slack:channel:<id>`); NULL/empty
-- never excludes a document from an unfiltered query. `source_last_editor` is
-- who last edited it, captured at ingest so "top editors" is a GROUP BY.
--
-- Document-level access, captured at sync from the source's sharing.
-- `doc_is_public` defaults TRUE (providers with no ACL, e.g. Notion, keep
-- "readable by the indexing scope"). `doc_viewers` holds ACL entries
-- (lowercased emails, `domain:<host>`, `channel:<id>`), not user ids, since
-- files are shared before people sign up; ignored when public. Fail-closed
-- happens at write time (app/ingestion/pipeline.py): no readable sharing means
-- the connected account only.
--
-- `source_meta` is knowledge-graph metadata an adapter saw while fetching
-- (`sources.meta`); the graph is rebuilt only from these rows. NULL = not
-- captured. `source_editor_key` is the editor's identity (`slack:U123`,
-- `email:ada@x.com`), never a display name.
--
-- `tables_checked_at`: when the dataset adapters last read the document.
-- NULL = never; `backfill_tables` reads a bounded batch per sync.
CREATE TABLE IF NOT EXISTS documents (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id               UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    title                TEXT NOT NULL,
    source_uri           TEXT,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    source_external_id   TEXT,
    source_last_modified TIMESTAMPTZ,
    source_provider      TEXT,
    tags                 TEXT[],
    source_last_editor   TEXT,
    doc_is_public        BOOLEAN NOT NULL DEFAULT TRUE,
    doc_viewers          TEXT[],
    source_meta          JSONB,
    source_editor_key    TEXT,
    workspace_id         UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    tables_checked_at    TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_documents_org ON documents (org_id);
CREATE INDEX IF NOT EXISTS idx_documents_tags ON documents USING gin (tags);
-- GIN, because the retrieval predicate is an array OVERLAP (`&&`) evaluated
-- per candidate row inside the same WHERE clause that already pins org_id.
CREATE INDEX IF NOT EXISTS idx_documents_viewers ON documents USING gin (doc_viewers);
CREATE INDEX IF NOT EXISTS idx_documents_workspace ON documents (workspace_id);
CREATE INDEX IF NOT EXISTS idx_documents_tables_unchecked
    ON documents (org_id, source_provider) WHERE tables_checked_at IS NULL;
-- Chunks it should have context for have none yet (deferred, the day's
-- background calls spent, a 429): a later sync's enrich takes it up.
ALTER TABLE documents ADD COLUMN IF NOT EXISTS context_pending BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_documents_context_pending
    ON documents (org_id, source_provider) WHERE context_pending;
-- Sync uniqueness includes workspace_id. NULLs are distinct in a plain
-- UNIQUE, so two partial unique indexes: org-wide and per space.
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_org_provider_external_orgwide
    ON documents (org_id, source_provider, source_external_id)
    WHERE workspace_id IS NULL AND source_external_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_org_provider_external_workspace
    ON documents (org_id, source_provider, source_external_id, workspace_id)
    WHERE workspace_id IS NOT NULL AND source_external_id IS NOT NULL;

-- Organise duplicates (app/organise/): two documents of ONE scope that are
-- copies by their words (`duplicate`) or one inside the other (`contained`).
-- A group of copies is several rows. The weekly run refreshes `open` rows and
-- never reopens a `dismissed` one ("not duplicates"); `resolved` keeps who
-- chose which copy. Rows go with either document.
CREATE TABLE IF NOT EXISTS duplicate_pairs (
    org_id       UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    doc_a        UUID NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    doc_b        UUID NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    verdict      TEXT NOT NULL CHECK (verdict IN ('duplicate', 'contained', 'outdated', 'conflict')),
    status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'dismissed', 'resolved')),
    kept_doc     UUID REFERENCES documents (id) ON DELETE SET NULL,
    decided_by   UUID REFERENCES users (id) ON DELETE SET NULL,
    decided_at   TIMESTAMPTZ,
    found_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (org_id, doc_a, doc_b),
    CHECK (doc_a < doc_b)
);
CREATE INDEX IF NOT EXISTS idx_duplicate_pairs_scope
    ON duplicate_pairs (org_id, workspace_id, status);
-- Old versions (`outdated`: kept_doc is the newer one) and conflicting figures
-- (`conflict`: never kept, only dismissed) share the table with copies.
ALTER TABLE duplicate_pairs DROP CONSTRAINT IF EXISTS duplicate_pairs_verdict_check;
ALTER TABLE duplicate_pairs ADD CONSTRAINT duplicate_pairs_verdict_check
    CHECK (verdict IN ('duplicate', 'contained', 'outdated', 'conflict'));
-- A conflict's lines as the weekly run judged them (same subject: detect.same_subject),
-- `[[line in doc_a, line in doc_b], ...]`. Read on a page view instead of re-judged,
-- so a view makes no embedding call. NULL before the column: worked out as before.
ALTER TABLE duplicate_pairs ADD COLUMN IF NOT EXISTS conflict_lines JSONB;
-- Possibly outdated (app/organise/stale.py): a lone document the reviewer said is
-- "Still current". It is not listed again until `decided_at` is a year old.
-- Rows go with the document.
CREATE TABLE IF NOT EXISTS organise_still_current (
    org_id      UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    document_id UUID NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    decided_by  UUID REFERENCES users (id) ON DELETE SET NULL,
    decided_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (org_id, document_id)
);
-- Cleanup asks a document's OWNER first (app/organise/owners.py): one row per
-- document waiting on its owner, refreshed by the weekly run. `asked_at` starts
-- the 14 days before the admin is told too; `emailed_at` is the weekly digest.
-- Rows go with the document, the space, or the owner (a member who left: the
-- admin decides).
CREATE TABLE IF NOT EXISTS organise_asks (
    org_id       UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    document_id  UUID NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    owner_id     UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    asked_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    emailed_at   TIMESTAMPTZ,
    PRIMARY KEY (org_id, document_id)
);
CREATE INDEX IF NOT EXISTS idx_organise_asks_owner ON organise_asks (org_id, owner_id);
-- A file the reviewer removed from Handbook only (it stays in its tool, e.g. a
-- Drive file only its owner can trash). Sync skips it until the row goes.
CREATE TABLE IF NOT EXISTS organise_removed (
    org_id       UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    provider     TEXT NOT NULL,
    external_id  TEXT NOT NULL,
    title        TEXT,
    removed_by   UUID REFERENCES users (id) ON DELETE SET NULL,
    removed_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_organise_removed_orgwide
    ON organise_removed (org_id, provider, external_id) WHERE workspace_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_organise_removed_workspace
    ON organise_removed (org_id, workspace_id, provider, external_id) WHERE workspace_id IS NOT NULL;

-- Chunks of a document with their embedding. org_id is denormalized for the
-- tenant filter. One partition per organization (end of this file), so a
-- search walks only that org's vectors.
-- `content_tsv` is the full-text side of hybrid retrieval, fused with vector
-- search by RRF (app/rag/retrieval.py). `injection_score` is the RAW
-- prompt-injection probability (app/guard/; threshold changes need no rescan)
-- and `injection_model` the scorer; NULL = unscored, never clean or flagged.
CREATE TABLE IF NOT EXISTS chunks (
    id              UUID NOT NULL DEFAULT gen_random_uuid(),
    org_id          UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    document_id     UUID NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    chunk_index     INT  NOT NULL,
    content         TEXT NOT NULL,
    embedding   halfvec(1024) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    content_tsv     tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    injection_score REAL,
    injection_model TEXT,
    workspace_id    UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    PRIMARY KEY (org_id, id)
) PARTITION BY LIST (org_id);
-- No org_id index: within a partition every row has the same org_id, and
-- given one the planner preferred it to the vector index below.
CREATE INDEX IF NOT EXISTS idx_chunks_content_tsv ON chunks USING gin (content_tsv);
CREATE INDEX IF NOT EXISTS idx_chunks_workspace ON chunks (workspace_id);
-- HNSW cosine index, per partition. Isolation does not depend on it: the
-- org_id filter and row-level policy do.
CREATE INDEX IF NOT EXISTS idx_chunks_embedding
    ON chunks USING hnsw (embedding halfvec_cosine_ops);

-- Contextual-retrieval prefixes by chunk text hash, so an edited document asks
-- the model only for its new or changed chunks. Ingest replaces a changed
-- document's row (a new id), so it reads these first and carries the matching
-- ones over; the FK drops them with the document, so none outlives its text.
CREATE TABLE IF NOT EXISTS chunk_contexts (
    org_id      UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    document_id UUID NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    chunk_hash  TEXT NOT NULL,
    prefix      TEXT NOT NULL,
    PRIMARY KEY (document_id, chunk_hash)
);

-- Conversations: turns grouped for follow-ups. A conversation is PERSONAL
-- (`user_id`). `summary` is the running compression of older turns and
-- `folded_through` how far it has folded, as a `turn_index` (NULL = nothing
-- yet); folded turns are marked, not deleted. `title` is one the person typed
-- (NULL = the first question); `pinned_at` NULL = not pinned.
CREATE TABLE IF NOT EXISTS conversations (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id         UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    summary        TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    workspace_id   UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    user_id        UUID REFERENCES users (id) ON DELETE CASCADE,
    folded_through INT,
    title          TEXT,
    pinned_at      TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_conversations_org ON conversations (org_id);
CREATE INDEX IF NOT EXISTS idx_conversations_workspace ON conversations (workspace_id);
CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations (org_id, user_id);

-- One question and its answer in a conversation (org_id denormalized).
-- `cited`: the sources shown under the answer (links already checked
-- http(s)). `chart`: the chart as drawn, a SNAPSHOT, so a reopened chart never
-- disagrees with the words beside it; NULL without a chart. `meta`: who
-- answered (source, agent, tools, files, live reads, model, passage count).
CREATE TABLE IF NOT EXISTS conversation_turns (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    org_id          UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    turn_index      INT  NOT NULL,
    question        TEXT NOT NULL,
    answer          TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    workspace_id    UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    cited           JSONB,
    chart           JSONB,
    meta            JSONB
);
CREATE INDEX IF NOT EXISTS idx_turns_conversation ON conversation_turns (conversation_id);
-- Ask a friend: the Slack DM ("TEAM:CHANNEL") a note went to. Every DM message of a
-- signed-in asker is matched against it, so it is indexed; only sent notes have one.
CREATE INDEX IF NOT EXISTS idx_turns_ask_friend_dm
    ON conversation_turns ((meta->'ask_friend_sent'->>'dm'))
    WHERE meta->'ask_friend_sent' ? 'dm';
-- The asker's replied notes (the bell, on every page).
CREATE INDEX IF NOT EXISTS idx_turns_ask_friend_replied
    ON conversation_turns (conversation_id)
    WHERE meta->'ask_friend_sent' ? 'replied_at';

-- Last turn's retrieved chunks, one row per conversation, as JSON. The pipeline
-- reuses them when the next question is close enough (no LLM call). No vectors
-- stored; recomputed from `content`. Cascades with its conversation.
CREATE TABLE IF NOT EXISTS conversation_last_retrieval (
    conversation_id UUID PRIMARY KEY REFERENCES conversations (id) ON DELETE CASCADE,
    org_id          UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    chunks          TEXT NOT NULL,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Org-creation request queue: a new company's first user waits as `pending`
-- until the platform owner approves from the email. Approve/reject tokens are
-- single-use possession tokens stored as SHA-256 hashes only; the status
-- guard (status = 'pending') is the one-time-use gate.
CREATE TABLE IF NOT EXISTS org_signup_requests (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email              TEXT NOT NULL,
    company_name       TEXT NOT NULL,
    status             TEXT NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'approved', 'rejected')),
    reject_reason      TEXT,
    org_id             UUID REFERENCES organizations (id) ON DELETE SET NULL,
    reviewed_at        TIMESTAMPTZ,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    approve_token_hash TEXT,
    reject_token_hash  TEXT,
    action_expires_at  TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_org_signup_requests_status ON org_signup_requests (status);
-- One PENDING request per email; re-submitting after a rejection is allowed.
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_signup_requests_email_pending
    ON org_signup_requests (email) WHERE status = 'pending';

-- Per-org, per-provider OAuth credentials, encrypted at rest
-- (app/security/crypto.py). Every lookup filters by org_id.
-- workspace_id NULL = org-wide, else a space's connection: two partial unique
-- indexes, since NULLs are distinct in a plain UNIQUE; ON CONFLICT targets one
-- by its WHERE (app/auth/credentials.py::save_connection).
-- `source_config`: provider-specific scope (Drive folder, Slack channels,
-- Linear teams, Forms ids); NULL for providers that need none (Notion).
-- `needs_reauth`: sticky "needs reconnect" for the Sources card, set on a
-- failed refresh or an upstream 401, cleared on reconnect or a good live call.
-- Automatic sync: a service flagged a change (`sync_requested_at`, from a
-- webhook) or the interval passed (`last_sync_at`). The flag is not a queue:
-- fifty pushes make one job. Webhooks never ingest inline.
CREATE TABLE IF NOT EXISTS oauth_connections (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id                  UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    provider                TEXT NOT NULL,
    external_workspace_id   TEXT NOT NULL,
    external_workspace_name TEXT,
    access_token_encrypted  TEXT NOT NULL,
    refresh_token_encrypted TEXT,
    expires_at              TIMESTAMPTZ,
    connected_by_user_id    UUID REFERENCES users (id) ON DELETE SET NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    workspace_id            UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    source_config           JSONB,
    needs_reauth            BOOLEAN NOT NULL DEFAULT false,
    reauth_reason           TEXT,
    sync_requested_at       TIMESTAMPTZ,
    last_sync_at            TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_oauth_connections_org ON oauth_connections (org_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_connections_org_provider_orgwide
    ON oauth_connections (org_id, provider) WHERE workspace_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_connections_org_provider_workspace
    ON oauth_connections (org_id, provider, workspace_id) WHERE workspace_id IS NOT NULL;
-- Partial: only rows actually waiting are scanned, and "waiting" is the
-- common-case empty set.
CREATE INDEX IF NOT EXISTS idx_oauth_connections_sync_requested
    ON oauth_connections (sync_requested_at)
    WHERE sync_requested_at IS NOT NULL;

-- Drive push: one `changes.watch` channel per Google connection, re-watched
-- before `expires_at` (channels expire within a week). `token_hash` is the
-- SHA-256 of the channel token; a notification that does not match is ignored.
CREATE TABLE IF NOT EXISTS drive_watch_channels (
    connection_id UUID PRIMARY KEY REFERENCES oauth_connections (id) ON DELETE CASCADE,
    channel_id    TEXT NOT NULL UNIQUE,
    resource_id   TEXT NOT NULL,
    token_hash    TEXT NOT NULL,
    expires_at    TIMESTAMPTZ NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Ingestion jobs: a durable, pollable record drained by a Postgres-backed
-- worker (app/jobs/), so a crashed worker never loses a job. workspace_id is
-- the space the fetched content belongs to (NULL = org-wide).
-- `phase`/`total_documents`/`processed_documents`: live progress, so polling
-- shows a moving sync. `attempts`: crash-loop breaker; after
-- `INGEST_MAX_JOB_ATTEMPTS` a job that kills its process fails loudly.
-- `progress_at`: heartbeat on every progress report. `alive_at`: process
-- liveness, beaten every 30s while a worker holds the job; a restart requeues
-- only jobs whose process stopped beating, never one another live instance is
-- running. `permission_unreadable_documents`: files this run could not read
-- the SHARING of (on the job, so the notification clears on a later 0).
CREATE TABLE IF NOT EXISTS ingestion_jobs (
    id                              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id                          UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    connection_id                   UUID NOT NULL REFERENCES oauth_connections (id) ON DELETE CASCADE,
    status                          TEXT NOT NULL DEFAULT 'queued'
                                    CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    doc_count                       INT,
    error                           TEXT,
    started_at                      TIMESTAMPTZ,
    finished_at                     TIMESTAMPTZ,
    created_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),
    workspace_id                    UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    phase                           TEXT,
    total_documents                 INT,
    processed_documents             INT NOT NULL DEFAULT 0,
    attempts                        INT NOT NULL DEFAULT 0,
    progress_at                     TIMESTAMPTZ,
    alive_at                        TIMESTAMPTZ,
    permission_unreadable_documents INT NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_org ON ingestion_jobs (org_id);
CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_status ON ingestion_jobs (status);
-- Each connection's latest job: Setup shows it, retention keeps it (jobs/retention.py).
CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_connection_time ON ingestion_jobs (connection_id, created_at DESC);
-- At most one queued/running job per connection (two parallel POST /ingest
-- calls both passed has_active_job()).
CREATE UNIQUE INDEX IF NOT EXISTS idx_ingestion_jobs_one_active_per_connection
    ON ingestion_jobs (connection_id)
    WHERE status IN ('queued', 'running');

-- Single-use magic-link tokens: only a hash is stored; `consumed_at` keeps a
-- leaked token single-use, `expires_at` bounds it. Sessions come only from a
-- successful consume.
CREATE TABLE IF NOT EXISTS magic_link_tokens (
    token_hash  TEXT PRIMARY KEY,
    email       TEXT NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_magic_link_tokens_email ON magic_link_tokens (email);

-- A member's PRIOR sign-in addresses (`auth/email_change.py`), so grants to an
-- old address keep matching. One owner per address; every row was proven.
-- An alias another `users` row signs in with is ignored on read.
CREATE TABLE IF NOT EXISTS user_email_aliases (
    email      TEXT PRIMARY KEY,
    user_id    UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_user_email_aliases_user ON user_email_aliases (user_id);

-- A pending email change: a single-use token mailed to the NEW address. Apart
-- from magic_link_tokens so it can never log anyone in; hashed; `user_id`
-- bound from the session.
CREATE TABLE IF NOT EXISTS email_change_requests (
    token_hash  TEXT PRIMARY KEY,
    user_id     UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    new_email   TEXT NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_email_change_requests_user ON email_change_requests (user_id);

-- Single-use OAuth `state` (CSRF/replay), consumed on lookup and scoped to the
-- admin's org_id at issue, so the callback trusts nothing from the client.
-- `workspace_id`: the space a connect flow is for (NULL = org-wide).
-- `user_id`: the PERSON who started a person-bound flow ("Link your GitHub
-- account"); NULL for connect flows. Read from here, never the request.
-- `code_verifier`: an MCP sign-in's PKCE verifier (encrypted).
CREATE TABLE IF NOT EXISTS oauth_states (
    state         TEXT PRIMARY KEY,
    org_id        UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    provider      TEXT NOT NULL,
    expires_at    TIMESTAMPTZ NOT NULL,
    consumed_at   TIMESTAMPTZ,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    workspace_id  UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    user_id       UUID REFERENCES users (id) ON DELETE CASCADE,
    code_verifier TEXT
);

-- GitHub connect: the user token parked while they choose which installation
-- to bind. Single-use, short TTL, Fernet-encrypted; holding the random
-- ``token`` is the capability.
CREATE TABLE IF NOT EXISTS github_install_pending (
    token                      TEXT PRIMARY KEY,
    org_id                     UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id               UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    access_token_encrypted     TEXT NOT NULL,
    refresh_token_encrypted    TEXT,
    token_expires_at           TIMESTAMPTZ,
    expires_at                 TIMESTAMPTZ NOT NULL,
    consumed_at                TIMESTAMPTZ,
    created_at                 TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_github_install_pending_expires
    ON github_install_pending (expires_at);

-- Recurring activity reports: a member's question against one connected
-- service. The row is also the queue entry (definition + run state).
-- Provider is validated by the app, not a CHECK. Personal: every read and
-- write filters on BOTH org_id and user_id. workspace_id NULL = org-wide, else
-- a space's connection (always with org_id). `claimed_at`: when the running
-- run was claimed; a restart requeues only runs old enough to be dead.
CREATE TABLE IF NOT EXISTS schedulers (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id        UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    user_id       UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    connection_id UUID NOT NULL REFERENCES oauth_connections (id) ON DELETE CASCADE,
    provider      TEXT NOT NULL,
    frequency     TEXT NOT NULL CHECK (frequency IN ('daily', 'weekly', 'monthly')),
    prompt        TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'active'
                  CHECK (status IN ('active', 'running', 'failed')),
    last_run_at   TIMESTAMPTZ,
    next_run_at   TIMESTAMPTZ NOT NULL,
    attempts      INT NOT NULL DEFAULT 0,
    last_error    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    workspace_id  UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    claimed_at    TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_schedulers_org ON schedulers (org_id);
CREATE INDEX IF NOT EXISTS idx_schedulers_user ON schedulers (user_id);
CREATE INDEX IF NOT EXISTS idx_schedulers_due ON schedulers (next_run_at) WHERE status = 'active';

-- One generated report, so the email is a short "ready" note and a failed send
-- loses nothing. Labels are SNAPSHOTTED: a report is an immutable record, not
-- rewritten when a scheduler or space changes.
CREATE TABLE IF NOT EXISTS scheduler_reports (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    scheduler_id UUID REFERENCES schedulers (id) ON DELETE CASCADE,
    org_id       UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    user_id      UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    provider     TEXT NOT NULL,
    frequency    TEXT NOT NULL CHECK (frequency IN ('daily', 'weekly', 'monthly')),
    prompt       TEXT NOT NULL,
    space_name   TEXT,                     -- NULL = company-wide
    report_text  TEXT NOT NULL,
    items        JSONB NOT NULL DEFAULT '[]'::jsonb,
    notes        JSONB NOT NULL DEFAULT '[]'::jsonb,
    window_start TIMESTAMPTZ NOT NULL,
    window_end   TIMESTAMPTZ NOT NULL,
    delivered_to TEXT,                     -- NULL until the mail is accepted
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Each schedule's latest report: retention keeps it (jobs/retention.py).
CREATE INDEX IF NOT EXISTS idx_scheduler_reports_schedule_time
    ON scheduler_reports (scheduler_id, created_at DESC);
-- Every read is "this person's reports, newest first".
CREATE INDEX IF NOT EXISTS idx_scheduler_reports_owner
    ON scheduler_reports (org_id, user_id, created_at DESC);

-- One countable event from a connected source: every activity chart is a
-- GROUP BY here, so no chart holds a model-invented number. Narrow and
-- denormalized (actor/subject/state) so cross-provider charts are a WHERE.
-- `value` is the one number a fact may carry (NULL for counts). Scoped by
-- org_id, workspace_id nested. GitHub writes facts here through a facts-only
-- path; "GitHub embeds nothing" is about vectors.
-- `actor_key`: stable identity of `actor` (`github:<login>`, `slack:U123`) for
-- the graph, which never matches on names; NULL where the source gave none.
-- `attrs`: every other simple field the source returned (labels, priority,
-- project...), so a chart can group, filter or sum by it with no new column.
-- The chartable set is discovered (`insights/attr_catalog.py`).
CREATE TABLE IF NOT EXISTS activity_facts (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id       UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    provider     TEXT NOT NULL,          -- notion | google | linear | slack | github | forms
    kind         TEXT NOT NULL,          -- doc_changed | pr_opened | issue_completed | ...
    actor        TEXT,                   -- the person, when the source tells us
    subject      TEXT,                   -- repo | channel | team | doc title
    state        TEXT,                   -- issue state, sentiment label
    occurred_at  TIMESTAMPTZ NOT NULL,
    value        NUMERIC,                -- lead-time seconds, score; NULL = count-only
    url          TEXT,
    external_id  TEXT,                   -- for idempotent re-ingest, see below
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor_key    TEXT,
    attrs        JSONB NOT NULL DEFAULT '{}'::jsonb
);
-- Every read is "this scope, this provider, this window" -- the indexes mirror
-- that exactly rather than being general-purpose.
CREATE INDEX IF NOT EXISTS idx_activity_facts_scope
    ON activity_facts (org_id, provider, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_activity_facts_space
    ON activity_facts (org_id, workspace_id, provider, occurred_at DESC);
-- Re-syncing must not double counts. Partial unique indexes (NULL
-- workspace_id = org-wide); a NULL external_id cannot be deduplicated.
CREATE UNIQUE INDEX IF NOT EXISTS uq_activity_facts_org
    ON activity_facts (org_id, provider, kind, external_id)
    WHERE workspace_id IS NULL AND external_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_activity_facts_space
    ON activity_facts (org_id, workspace_id, provider, kind, external_id)
    WHERE workspace_id IS NOT NULL AND external_id IS NOT NULL;

-- In-chat file attachments: a file a person drops into one conversation.
-- Never embedded (it is not corpus, and `documents` is shared by the scope).
-- The bytes and text live in the object store (`storage_key`: the original
-- plus a plaintext companion); `content` is a fallback for rows without one.
-- `user_id` is checked on every read. Cascades from the conversation.
-- `truncated`: longer than the char budget, told to the asker and stated in
-- the prompt. `injection_score`: scored at upload (app/guard/live.py), NULL =
-- unscored; a flagged file is accepted but its prompt text leads with a
-- warning. `figures_read_at`: when figures were last read from its prose
-- (Chart mode); NULL = never, set even when none were found.
CREATE TABLE IF NOT EXISTS conversation_attachments (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    org_id          UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    user_id         UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    filename        TEXT NOT NULL,
    content_type    TEXT NOT NULL,
    char_count      INT  NOT NULL,
    truncated       BOOLEAN NOT NULL DEFAULT false,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    injection_score REAL,
    figures_read_at TIMESTAMPTZ,
    storage_key     TEXT
);
CREATE INDEX IF NOT EXISTS idx_conversation_attachments_owner
    ON conversation_attachments (conversation_id, org_id, user_id, created_at);

-- Stored files whose row is gone, until the object store confirms they are.
-- Filled by trigger on EVERY delete of an attachment row, the cascades from a
-- chat, a user or a company included, in the same transaction as the delete.
-- Drained by upkeep (`attachments.store.drain_storage_deletions`). Only keys
-- that were ours: no folder is ever listed and swept, which could take
-- another environment's.
CREATE TABLE IF NOT EXISTS storage_deletions (
    storage_key  TEXT PRIMARY KEY,
    attempts     INT NOT NULL DEFAULT 0,
    last_error   TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE OR REPLACE FUNCTION queue_storage_deletion() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO storage_deletions (storage_key) VALUES (OLD.storage_key)
    ON CONFLICT (storage_key) DO NOTHING;
    RETURN OLD;
END $$;
DROP TRIGGER IF EXISTS conversation_attachments_queue_storage ON conversation_attachments;
CREATE TRIGGER conversation_attachments_queue_storage
    AFTER DELETE ON conversation_attachments
    FOR EACH ROW WHEN (OLD.storage_key IS NOT NULL)
    EXECUTE FUNCTION queue_storage_deletion();

-- Tables found inside documents, kept as typed rows so charts sum with SQL
-- (app/doctables). Cascades with `documents`, so access is the document's
-- (`visibility_predicate` on the JOIN). `columns` is the profile
-- `[{key: "c0", name, type, unit, ...}]`; only `key` is ever spliced into SQL.
-- `origin` is the adapter that wrote it (`app/doctables/base.py`): `table`
-- (exact) or `text` (figures read from sentences, kept only when the quote
-- holds every cell); each adapter replaces only its own tables.
-- Tables inside an UPLOADED file have `attachment_id` set and `document_id`
-- NULL (exactly one). Access is the attachment's (uploader, that
-- conversation); `list_tables` joins documents, so uploads never reach anyone
-- else's chart. Cascades with the attachment.
CREATE TABLE IF NOT EXISTS doc_tables (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id        UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id  UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    document_id   UUID REFERENCES documents (id) ON DELETE CASCADE,
    position      INT NOT NULL,
    name          TEXT NOT NULL,
    columns       JSONB NOT NULL,
    row_count     INT NOT NULL,
    truncated     BOOLEAN NOT NULL DEFAULT FALSE,
    notes         TEXT[] NOT NULL DEFAULT '{}',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    origin        TEXT NOT NULL DEFAULT 'table' CHECK (origin IN ('table', 'text')),
    attachment_id UUID REFERENCES conversation_attachments (id) ON DELETE CASCADE,
    CONSTRAINT doc_tables_one_source CHECK ((document_id IS NULL) <> (attachment_id IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_doc_tables_scope ON doc_tables (org_id, workspace_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_doc_tables_origin
    ON doc_tables (document_id, origin, position);
CREATE UNIQUE INDEX IF NOT EXISTS uq_doc_tables_attachment_origin
    ON doc_tables (attachment_id, origin, position) WHERE attachment_id IS NOT NULL;

-- One row per table row: `cells` normalized by column key (unparseable cells
-- absent), `raw` as the document wrote it. `quote`: the exact sentence a
-- `text` row was read from, shown on hover; NULL for a real table's rows.
CREATE TABLE IF NOT EXISTS doc_table_rows (
    table_id UUID NOT NULL REFERENCES doc_tables (id) ON DELETE CASCADE,
    row_no   INT NOT NULL,
    cells    JSONB NOT NULL,
    raw      JSONB NOT NULL,
    quote    TEXT,
    PRIMARY KEY (table_id, row_no)
);
-- Rows named by a typed cell ("L-1008") are found through this index
-- (`store.rows_naming`), never a scan.
CREATE INDEX IF NOT EXISTS doc_table_rows_cells_lower
    ON doc_table_rows USING gin ((lower(raw::text)::jsonb));

-- A read marker for prose figures (`app/doctables/queue.py`): `done` = read,
-- no series; `unreadable` = the reply could not be used, retried by later
-- syncs up to a cap (`attempts`). Cascades with the document.
CREATE TABLE IF NOT EXISTS doc_text_queue (
    document_id  UUID PRIMARY KEY REFERENCES documents (id) ON DELETE CASCADE,
    org_id       UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    origin       TEXT NOT NULL,
    external_id  TEXT NOT NULL,
    title        TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('done', 'unreadable')),
    attempts     INT NOT NULL DEFAULT 0,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Releases this server has already emailed its admins about
-- (app/updates/announce.py). Not tenant data.
CREATE TABLE IF NOT EXISTS update_notices (
    version     TEXT PRIMARY KEY,
    notified_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One-time data fixes: this file reruns on every deploy, so each fix is
-- guarded by its own row here. Also `boot:<hash>` (scripts/boot.py).
CREATE TABLE IF NOT EXISTS schema_marks (
    name       TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Upload text lives only in the object store (no keys = uploads off). Uploads
-- whose text was kept in Postgres lose it with the column below, so they are
-- removed once rather than left reading as empty; an hour old at least, so an
-- upload in flight is never taken.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM schema_marks WHERE name = 'attachments_text_out_of_postgres') THEN
        IF EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_name = 'conversation_attachments' AND column_name = 'content') THEN
            DELETE FROM conversation_attachments
             WHERE storage_key IS NULL AND created_at < now() - interval '1 hour';
        END IF;
        INSERT INTO schema_marks (name) VALUES ('attachments_text_out_of_postgres');
    END IF;
END $$;
ALTER TABLE conversation_attachments DROP COLUMN IF EXISTS content;

-- Pinned charts had no screen left to use them; dropped with their routes.
DROP TABLE IF EXISTS insight_pins;

-- Gaps grouped by MEANING (`app/feedback/topics.py`). A topic is its first
-- question and embedding; later questions join the nearest in the same scope.
-- After `handled_at`, only newer questions count.
CREATE TABLE IF NOT EXISTS gap_topics (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id       UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    label        TEXT NOT NULL,
    embedding    halfvec(1024) NOT NULL,
    handled_at   TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_gap_topics_scope ON gap_topics (org_id, workspace_id);

-- Feedback and documentation gaps. `refusal = true, rating NULL` is written
-- automatically for an ungrounded answer; `rating = +1/-1` is a thumb with an
-- optional reason and comment. Question and answer are snapshotted (turns may
-- be swept, and some paths write none). `normalized_question` comes from the
-- resolved question. `user_id` is SET NULL (a gap outlives the person) and
-- kept so counts are distinct people. `gate_score` NULL = nothing matched;
-- below RAG_SIMILARITY_THRESHOLD = close but not close enough. `agent` and
-- `surface` say who answered and where: a gap on one surface only is a
-- routing bug.
CREATE TABLE IF NOT EXISTS feedback_and_gaps (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id              UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id        UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    user_id             UUID REFERENCES users (id) ON DELETE SET NULL,
    conversation_id     UUID REFERENCES conversations (id) ON DELETE CASCADE,
    question            TEXT NOT NULL,
    normalized_question TEXT NOT NULL,
    answer              TEXT,
    agent               TEXT,
    surface             TEXT NOT NULL DEFAULT 'web' CHECK (surface IN ('web', 'slack')),
    refusal             BOOLEAN NOT NULL DEFAULT false,
    gate_score          REAL,
    rating              SMALLINT CHECK (rating IN (-1, 1)),
    reason              TEXT,
    comment             TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    topic_id            UUID REFERENCES gap_topics (id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_feedback_org_recent
    ON feedback_and_gaps (org_id, created_at DESC);
-- The gap view groups by normalized question within an org and a window.
CREATE INDEX IF NOT EXISTS idx_feedback_org_question
    ON feedback_and_gaps (org_id, normalized_question);
CREATE INDEX IF NOT EXISTS idx_feedback_topic ON feedback_and_gaps (topic_id);

-- One row per person as each CONNECTOR knows them (Slack member, Drive editor,
-- GitHub login). `user_id` is set ONLY on proof: provider_email (same email in
-- the same org) or oauth (they signed in). Never by display name. A link
-- changes graph attribution, never access. `external_id` is the stable id or
-- `email:<addr>`; `user_id` SET NULL on member delete.
CREATE TABLE IF NOT EXISTS person_identities (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id       UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    provider     TEXT NOT NULL,
    external_id  TEXT NOT NULL,
    email        TEXT,
    display_name TEXT,
    user_id      UUID REFERENCES users (id) ON DELETE SET NULL,
    verified_by  TEXT CHECK (verified_by IN ('provider_email', 'oauth')),
    first_seen   TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (org_id, provider, external_id)
);
CREATE INDEX IF NOT EXISTS idx_person_identities_user
    ON person_identities (org_id, user_id) WHERE user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_person_identities_email
    ON person_identities (org_id, email) WHERE email IS NOT NULL;

-- The knowledge graph: one per scope, filtered per viewer at read. IDs and
-- relationships only, so nothing outlives a revocation; document evidence is
-- checked with the ONE visibility predicate on every walk.
--
-- `key` is stable across re-syncs (`<provider>:<external id>`, not
-- `documents.id`, which changes). People are per connector identity; a linked
-- member gets a `user:<id>` entity joined by `same_person` edges.
CREATE TABLE IF NOT EXISTS kg_entities (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id       UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    kind         TEXT NOT NULL,
    key          TEXT NOT NULL,
    name         TEXT NOT NULL,
    aliases      TEXT[],
    document_id  UUID REFERENCES documents (id) ON DELETE SET NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_kg_entities_org
    ON kg_entities (org_id, key) WHERE workspace_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_kg_entities_space
    ON kg_entities (org_id, workspace_id, key) WHERE workspace_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_kg_entities_name_trgm
    ON kg_entities USING gin (name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_kg_entities_aliases ON kg_entities USING gin (aliases);
CREATE INDEX IF NOT EXISTS idx_kg_entities_document ON kg_entities (document_id);

-- `valid_to` NULL = current; changes are CLOSED, not deleted. One current edge
-- per (src, dst, relation).
CREATE TABLE IF NOT EXISTS kg_edges (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id       UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    src_id       UUID NOT NULL REFERENCES kg_entities (id) ON DELETE CASCADE,
    dst_id       UUID NOT NULL REFERENCES kg_entities (id) ON DELETE CASCADE,
    relation     TEXT NOT NULL,
    valid_from   TIMESTAMPTZ NOT NULL DEFAULT now(),
    valid_to     TIMESTAMPTZ,
    last_seen    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_kg_edges_current
    ON kg_edges (src_id, dst_id, relation) WHERE valid_to IS NULL;
CREATE INDEX IF NOT EXISTS idx_kg_edges_src ON kg_edges (org_id, src_id);
CREATE INDEX IF NOT EXISTS idx_kg_edges_dst ON kg_edges (org_id, dst_id);

-- WHY an edge exists, and so who may see it; exactly one kind per row:
-- document_id (visible iff the viewer may open it), fact_id (scope-level),
-- or neither (`is_public`/`viewers`). NULL `is_public` there is NOT public.
CREATE TABLE IF NOT EXISTS kg_evidence (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    edge_id     UUID NOT NULL REFERENCES kg_edges (id) ON DELETE CASCADE,
    document_id UUID REFERENCES documents (id) ON DELETE CASCADE,
    fact_id     UUID REFERENCES activity_facts (id) ON DELETE CASCADE,
    is_public   BOOLEAN,
    viewers     TEXT[]
);
CREATE INDEX IF NOT EXISTS idx_kg_evidence_edge ON kg_evidence (edge_id);
CREATE INDEX IF NOT EXISTS idx_kg_evidence_document ON kg_evidence (document_id);
CREATE INDEX IF NOT EXISTS idx_kg_evidence_fact ON kg_evidence (fact_id);

-- Slack event ids already answered (app/api/slack_events.py). A cold start
-- can miss Slack's 3-second ack, and Slack resends the event; this answers each
-- event once, also when only a resend reached us. Rows older than a day are
-- deleted by the upkeep pass.
-- A question survives a restart: the event waits here as 'pending' (its text
-- in `event` ONLY until it is answered, then cleared), the answering process
-- beats `alive_at`, and the worker re-answers one whose process stopped
-- beating (`replay_lost_questions`), at most `attempts` times.
CREATE TABLE IF NOT EXISTS slack_event_receipts (
    event_id    TEXT PRIMARY KEY,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    status      TEXT NOT NULL DEFAULT 'done' CHECK (status IN ('pending', 'done')),
    team_id     TEXT,
    event       JSONB,
    alive_at    TIMESTAMPTZ,
    attempts    INT NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_slack_event_receipts_pending
    ON slack_event_receipts (alive_at) WHERE status = 'pending';

-- Secrets of the whole deployment (not a company's), encrypted like every
-- credential. First: the Notion webhook's verification token, which Notion
-- shows nowhere and which used to reach the logs (app/api/webhooks.py).
CREATE TABLE IF NOT EXISTS deployment_secrets (
    name            TEXT PRIMARY KEY,
    value_encrypted TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The limits a company's admin sets on its OWN key (Admin > Model;
-- app/security/ai_spend.py), in tokens, input and output together; 0 = no
-- limit. Handbook's own model keeps Handbook's limits.
CREATE TABLE IF NOT EXISTS org_ai_limits (
    org_id                    UUID PRIMARY KEY REFERENCES organizations (id) ON DELETE CASCADE,
    person_tokens_per_minute  INTEGER NOT NULL DEFAULT 0 CHECK (person_tokens_per_minute >= 0),
    person_tokens_per_day     INTEGER NOT NULL DEFAULT 0 CHECK (person_tokens_per_day >= 0),
    company_tokens_per_minute INTEGER NOT NULL DEFAULT 0 CHECK (company_tokens_per_minute >= 0),
    company_tokens_per_day    INTEGER NOT NULL DEFAULT 0 CHECK (company_tokens_per_day >= 0),
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Live-read audit: one row per live read. Never the token, never the result text.
CREATE TABLE IF NOT EXISTS live_tool_calls (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id          UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id    UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    user_id         UUID REFERENCES users (id) ON DELETE SET NULL,
    conversation_id UUID,
    provider        TEXT NOT NULL,
    external_id     TEXT NOT NULL,
    mode            TEXT NOT NULL,
    outcome         TEXT NOT NULL,
    truncated       BOOLEAN NOT NULL DEFAULT FALSE,
    latency_ms      INT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_live_tool_calls_org_time
    ON live_tool_calls (org_id, created_at DESC);

-- Personal memory: a few facts per person, written only from their own
-- questions, used to read the question, never as evidence. Private to
-- (org_id, user_id). Dies with its chat unless pinned. Switched by
-- `organizations.memory_enabled` and `users.memory_enabled`.
CREATE TABLE IF NOT EXISTS user_memory (
    id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id                 UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    user_id                UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    kind                   TEXT NOT NULL,
    text                   TEXT NOT NULL,
    source_conversation_id UUID REFERENCES conversations (id) ON DELETE CASCADE,
    pinned                 BOOLEAN NOT NULL DEFAULT FALSE,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    announced              BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_user_memory_text
    ON user_memory (org_id, user_id, lower(text));
CREATE INDEX IF NOT EXISTS idx_user_memory_owner ON user_memory (org_id, user_id, created_at DESC);

-- Agent mode (Act): tables no read path touches.
--
-- A person's OWN token for acting in a tool (MCP sign-ins, `mcp:<id>`, and
-- Ask a friend's `slack_user`); never used for reads or sync. Cascades with
-- the person.
CREATE TABLE IF NOT EXISTS user_connections (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id                  UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    user_id                 UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    provider                TEXT NOT NULL,
    external_user_id        TEXT NOT NULL,
    external_user_name      TEXT,
    scopes                  TEXT[] NOT NULL DEFAULT '{}',
    access_token_encrypted  TEXT NOT NULL,
    refresh_token_encrypted TEXT,
    expires_at              TIMESTAMPTZ,
    needs_reauth            BOOLEAN NOT NULL DEFAULT false,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (org_id, user_id, provider)
);

-- Which actions are switched on. workspace_id NULL is the org's setting; a
-- space's row can only switch an action OFF there (policy.is_enabled).
-- The `organise` row is "Organise duplicates" (app/organise/store.py), same rule.
CREATE TABLE IF NOT EXISTS action_policies (
    org_id       UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    action       TEXT NOT NULL,
    enabled      BOOLEAN NOT NULL,
    updated_by   UUID REFERENCES users (id) ON DELETE SET NULL,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_action_policies_orgwide
    ON action_policies (org_id, action) WHERE workspace_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_action_policies_workspace
    ON action_policies (org_id, workspace_id, action) WHERE workspace_id IS NOT NULL;

-- Chains: a request whose next step needs an approved card's result. The
-- model's conversation waits for the cards; pinned to org and user, and
-- lives no longer than its cards.
CREATE TABLE IF NOT EXISTS act_runs (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id             UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id       UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    user_id            UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    surface            JSONB NOT NULL,
    question           TEXT NOT NULL,
    model              TEXT,
    messages           JSONB NOT NULL,
    found              JSONB NOT NULL DEFAULT '[]',
    sources            JSONB NOT NULL DEFAULT '[]',
    -- waiting: paused at its cards' calls, answered once they are decided;
    -- standby: an older paused run, continued the same way.
    status             TEXT NOT NULL DEFAULT 'waiting'
                       CHECK (status IN ('waiting', 'standby', 'resuming', 'done')),
    steps              INT NOT NULL DEFAULT 1,
    drafted            JSONB NOT NULL DEFAULT '[]',
    expires_at         TIMESTAMPTZ NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_act_runs_owner ON act_runs (org_id, user_id, status);

-- One proposed write, proposal to outcome: the approval queue and the audit
-- log in one. The stored payload is what runs. A public exposure is refused by
-- a CHECK. `surface`: where a proposal was made decides what it may read and
-- where it may post, and an admin switches each Slack surface on apart.
-- `original_payload`: the model's draft as first proposed, kept on the first
-- edit so the log shows both what the model wrote and what was approved.
CREATE TABLE IF NOT EXISTS actions (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id           UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id     UUID REFERENCES workspaces (id) ON DELETE SET NULL,
    user_id          UUID REFERENCES users (id) ON DELETE SET NULL,
    conversation_id  UUID,
    surface          TEXT NOT NULL CHECK (surface IN ('web', 'slack_dm', 'slack_channel')),
    action           TEXT NOT NULL,
    target           JSONB NOT NULL,
    payload          JSONB NOT NULL,
    payload_hash     TEXT NOT NULL,
    sources          JSONB NOT NULL DEFAULT '[]',
    exposure         TEXT NOT NULL DEFAULT 'none'
                     CHECK (exposure IN ('none', 'narrower', 'wider', 'unknown')),
    acknowledged     BOOLEAN NOT NULL DEFAULT false,
    status           TEXT NOT NULL DEFAULT 'proposed'
                     CHECK (status IN ('proposed', 'executing', 'succeeded', 'failed',
                                       'unknown', 'rejected', 'expired')),
    expires_at       TIMESTAMPTZ NOT NULL,
    decided_at       TIMESTAMPTZ,
    executed_at      TIMESTAMPTZ,
    result           JSONB,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    original_payload JSONB,
    run_id           UUID REFERENCES act_runs (id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_actions_org_time ON actions (org_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_actions_user_status ON actions (org_id, user_id, status);
CREATE INDEX IF NOT EXISTS idx_actions_proposed_expiry
    ON actions (expires_at) WHERE status = 'proposed';
-- A deleted space must not turn its pending drafts company-wide: the FK sets
-- workspace_id NULL, and a NULL draft is then checked against the company's
-- switches only. Expired first, so no one can approve them.
CREATE OR REPLACE FUNCTION expire_space_drafts() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    UPDATE actions SET status = 'expired'
     WHERE workspace_id = OLD.id AND status = 'proposed';
    RETURN OLD;
END $$;
DROP TRIGGER IF EXISTS workspaces_expire_drafts ON workspaces;
CREATE TRIGGER workspaces_expire_drafts
    BEFORE DELETE ON workspaces
    FOR EACH ROW EXECUTE FUNCTION expire_space_drafts();

-- MCP servers, added by admins only. Tools start OFF; ``tool_modes`` holds
-- each tool's mode ("lookup" or "write") with its schema hash, so a changed
-- tool is off again. Each person signs in (user_connections 'mcp:<id>').
CREATE TABLE IF NOT EXISTS mcp_servers (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id      UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    url         TEXT NOT NULL,
    auth        TEXT NOT NULL CHECK (auth IN ('none', 'oauth')),
    oauth       JSONB,
    tools       JSONB NOT NULL DEFAULT '[]',
    tool_modes  JSONB NOT NULL DEFAULT '{}',
    enabled     BOOLEAN NOT NULL DEFAULT true,
    created_by  UUID REFERENCES users (id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_mcp_servers_org_url ON mcp_servers (org_id, url);

-- A company's own Google or Slack app (`app/auth/org_apps.py`). `app_key`
-- exists before the keys (it goes into the Slack template), so client_id NULL
-- means not set up; it only picks a Slack signing secret.
CREATE TABLE IF NOT EXISTS org_connector_apps (
    org_id                   UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    provider                 TEXT NOT NULL CHECK (provider IN ('google', 'slack')),
    app_key                  TEXT NOT NULL UNIQUE,
    client_id                TEXT,
    client_secret_encrypted  TEXT,
    signing_secret_encrypted TEXT,
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (org_id, provider)
);

-- Ask a friend: a colleague's answer suggested for everyone. Indexed (provider
-- 'handbook', external id = this id) only once the colleague agreed and the admin
-- (company) or the space's owner (space) approved. One suggestion per turn.
-- `question_embedding`: a new suggestion is compared question to question with
-- the approved ones in its scope (`similar_to`; the approver may replace a
-- close one). `from_reply`: offered to the colleague the moment they replied;
-- their Share re-reads the reply. `files`: files in the reply, named until
-- they press Share, then read (text or the reason it could not be).
CREATE TABLE IF NOT EXISTS ask_friend_answers (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id             UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    workspace_id       UUID REFERENCES workspaces (id) ON DELETE CASCADE,
    conversation_id    UUID NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    turn_index         INTEGER NOT NULL,
    asker_id           UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    friend_id          UUID REFERENCES users (id) ON DELETE SET NULL,
    friend_name        TEXT NOT NULL,
    question           TEXT NOT NULL,
    answer             TEXT NOT NULL,
    status             TEXT NOT NULL DEFAULT 'awaiting_friend' CHECK (status IN
                       ('awaiting_friend', 'awaiting_review', 'approved', 'declined', 'rejected', 'removed')),
    -- The colleague's Slack user id: only that account's Share click counts.
    friend_slack       TEXT,
    similar_to         UUID REFERENCES ask_friend_answers (id) ON DELETE SET NULL,
    edited             BOOLEAN NOT NULL DEFAULT false,
    decided_by         UUID REFERENCES users (id) ON DELETE SET NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    question_embedding halfvec(1024),
    from_reply         BOOLEAN NOT NULL DEFAULT false,
    files              JSONB,
    UNIQUE (conversation_id, turn_index)
);
CREATE INDEX IF NOT EXISTS idx_ask_friend_answers_waiting
    ON ask_friend_answers (org_id, status) WHERE status IN ('awaiting_friend', 'awaiting_review');

-- One chunks partition per org in its own schema, readable only through
-- `chunks` and its row-level policy. SECURITY DEFINER: only the owner of
-- `chunks` may add or drop a partition.
CREATE SCHEMA IF NOT EXISTS chunk_partitions;

CREATE OR REPLACE FUNCTION create_chunk_partition(org UUID) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    EXECUTE format(
        'CREATE TABLE IF NOT EXISTS chunk_partitions.%I PARTITION OF chunks FOR VALUES IN (%L)',
        'org_' || replace(org::text, '-', ''), org);
END $$;
REVOKE EXECUTE ON FUNCTION create_chunk_partition(UUID) FROM PUBLIC;

CREATE OR REPLACE FUNCTION chunk_partition_on_org_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    PERFORM create_chunk_partition(NEW.id);
    RETURN NEW;
END $$;

-- BEFORE the delete: dropping the partition removes its rows at once, instead
-- of the cascade deleting them one by one, and leaves no empty table behind.
CREATE OR REPLACE FUNCTION chunk_partition_on_org_delete() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    EXECUTE format('DROP TABLE IF EXISTS chunk_partitions.%I',
                   'org_' || replace(OLD.id::text, '-', ''));
    RETURN OLD;
END $$;

DROP TRIGGER IF EXISTS organizations_chunk_partition_insert ON organizations;
CREATE TRIGGER organizations_chunk_partition_insert
    AFTER INSERT ON organizations
    FOR EACH ROW EXECUTE FUNCTION chunk_partition_on_org_insert();
DROP TRIGGER IF EXISTS organizations_chunk_partition_delete ON organizations;
CREATE TRIGGER organizations_chunk_partition_delete
    BEFORE DELETE ON organizations
    FOR EACH ROW EXECUTE FUNCTION chunk_partition_on_org_delete();

-- Every organization has its partition, including one created by a process
-- still running code from before the trigger.
SELECT create_chunk_partition(id) FROM organizations;

-- Row-level security on chunks. Pooled connections act as `handbook_app` and
-- see only the transaction's org (`get_connection(org_id=...)`), none if
-- unset. `app.all_orgs` is for cross-tenant background jobs. Migrations run
-- as the owner, which the policy skips.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'handbook_app') THEN
        CREATE ROLE handbook_app NOLOGIN NOBYPASSRLS;
    END IF;
END $$;
GRANT handbook_app TO CURRENT_USER;
GRANT USAGE ON SCHEMA public TO handbook_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO handbook_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO handbook_app;

ALTER TABLE chunks ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS chunks_one_org ON chunks;
CREATE POLICY chunks_one_org ON chunks TO handbook_app
    USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid
           OR current_setting('app.all_orgs', true) = 'on')
    WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid
                OR current_setting('app.all_orgs', true) = 'on');
