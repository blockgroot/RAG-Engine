/** Closed set so categories group: "out of date" means re-sync, "incorrect"
 *  means rewrite. Anything else goes in the comment. */
export const FEEDBACK_REASONS = [
  { value: "incorrect", label: "Incorrect information" },
  { value: "out_of_date", label: "Out of date" },
  { value: "unhelpful", label: "Too long / unhelpful" },
] as const;

export type FeedbackReason = (typeof FEEDBACK_REASONS)[number]["value"];

/** Questions people couldn't get answered, grouped by meaning. Counts only,
 *  never who asked. */
export interface GapTopic {
  id: string;
  /** The first question asked on this topic, in the asker's own words. */
  label: string;
  /** Enough different people hit it for the bell to say so. */
  alerting: boolean;
  missing_people: number;
  wrong_people: number;
  questions: string[];
  /** Null: nothing came close (the document is missing). A number: something
   *  related exists but was too weak a match. */
  best_score: number | null;
  wrong_answer: string | null;
  wrong_reason: string | null;
  wrong_comment: string | null;
  surfaces: string[];
  last_asked: string;
}

export interface ConversationSummary {
  id: string;
  /** The first question asked. No generated title: one more thing to keep
   *  true, and people recognise a chat by what they asked. */
  title: string | null;
  turn_count: number;
  attachment_count: number;
  created_at: string;
  last_activity_at: string;
  /** Pinned chats come first in the list. */
  pinned?: boolean;
  /** The title is one the person typed, not the first question. */
  renamed?: boolean;
}

export interface ConversationTurn {
  turn_index: number;
  question: string;
  answer: string;
  created_at: string;
  /** Sources drawn under this answer. Empty on a turn saved before they were kept. */
  cited?: { n: number; document_id: string; title: string | null; provider: string | null; url: string | null }[];
  /** The chart drawn with this answer, as it was drawn. Absent when there was none. */
  chart?: { panel: InsightPanel; period: string | null } | null;
  /** Who answered, for the provenance pill. Absent on a turn saved before it was kept. */
  meta?: TurnMeta | null;
}

export interface TurnMeta {
  source: string;
  agent?: string;
  connected_providers?: string[];
  attachments?: string[];
  live_sources?: { provider: string; fetched_at: string }[];
  model?: string | null;
  citation_count: number;
  /** "No answer found": Ask a friend is offered on this turn. */
  ask_friend?: boolean;
  /** The one colleague this turn was sent to. */
  ask_friend_sent?: AskFriendSent;
}

export interface AskFriendPerson {
  user_id: string;
  name: string;
  email: string;
}

export interface AskFriendInput {
  conversationId: string;
  question: string;
  recipientUserId: string;
  workspaceId?: string | null;
  /** The refused turn; the send is recorded on it (once per turn). */
  turnIndex?: number | null;
}


export interface AskFriendSent {
  to_name: string;
  to_user_id?: string;
  via: "slack" | "email";
  at: string;
  /** Absent on records from before statuses: delivered. "unknown": it may have arrived. */
  status?: "sending" | "sent" | "unknown";
  /** The reply: when it came, and a link to it in Slack. */
  replied_at?: string;
  reply_link?: string;
  /** An email note answered in Handbook: what the colleague wrote for the asker. */
  reply_text?: string;
  reply_seen?: boolean;
  /** The colleague's answer was suggested for everyone (`/answers/<id>`). */
  answer_id?: string;
}

/** The colleague's page for answering an email note in Handbook. */
export interface AskFriendReplyPage {
  question: string;
  asker_name: string;
  audience: string;
  answered: boolean;
  answer: string;
  shared: boolean;
}

/** A colleague's answer saved for everyone: the colleague's and the approver's view. */
export interface AskFriendAnswer {
  id: string;
  question: string;
  answer: string;
  status: "awaiting_friend" | "awaiting_review" | "approved" | "declined" | "rejected" | "removed" | "expired";
  friend_name: string;
  asker_name?: string;
  /** Who would get it: "everyone in the company" or "everyone in the X space". */
  audience?: string;
  mine_to_decide?: boolean;
  edited?: boolean;
  updated_at?: string;
  /** An approved answer in this scope that is already very close. */
  similar?: { id: string; question: string } | null;
  /** Files in the colleague's reply: read once they share (text preview, or why not). */
  files?: AskFriendFile[];
}

export interface AskFriendFile {
  name: string;
  chars: number;
  truncated: boolean;
  preview: string;
  error?: string | null;
  /** False until the colleague shares: only the name is known. */
  read: boolean;
}

/** Can this note go by Slack, as the asker? */
export type AskFriendSlack = "ready" | "connect" | "absent" | "off";

export interface RejectedFile {
  filename: string;
  /** Why this one file was refused — written for the uploader, so it is shown
   *  as-is rather than replaced with a generic message. */
  reason: string;
}

/** Partial success is the normal outcome: some files land, some are named
 *  with a reason. */
export interface UploadResult {
  attachments: Attachment[];
  rejected: RejectedFile[];
}

export interface Attachment {
  id: string;
  filename: string;
  char_count: number;
  /** File exceeded the server's budget; shown so a partial file never looks complete. */
  truncated: boolean;
  /** Parts of the file read like instructions to an AI. Still used as a
   *  source, but the model is told to treat all of it as data. */
  flagged?: boolean;
}

/** The address you sign in with, and the ones you used before. Documents shared
 *  with a prior address stay readable to you. */
export interface SignInEmails {
  email: string | null;
  prior: string[];
}

/** One of the member's own accounts in a connected tool, linked to them. */
export interface LinkedIdentity {
  id: string;
  provider: string;
  account: string;
  email: string | null;
  display_name: string | null;
  verified_by: "provider_email" | "oauth" | null;
  can_unlink: boolean;
}

export interface LinkedIdentities {
  identities: LinkedIdentity[];
  github_link_available: boolean;
}

export interface MemoryFact {
  id: string;
  kind: "preference" | "context" | "interest";
  text: string;
  pinned: boolean;
  created_at: string | null;
}

export interface PersonalMemory {
  /** Off for the whole deployment: nothing is remembered anywhere. */
  available: boolean;
  org_enabled: boolean;
  enabled: boolean;
  can_manage_org: boolean;
  facts: MemoryFact[];
}

export interface Me {
  user_id: string;
  org_id: string;
  org_name: string | null;
  email: string | null;
  /** What the person asked to be called; null until they have said. */
  name: string | null;
  role: "admin" | "member";
  has_connection: boolean;
  has_documents: boolean;
  sync_in_progress: boolean;
  latest_job_status: string | null;
  latest_doc_count: number | null;
  ready_to_ask: boolean;
  policy_ready: boolean;
  github_connected: boolean;
  /** Act (writes into connected tools) is switched on for Handbook. */
  act_enabled?: boolean;
  /** A self-hosted copy: the only kind with an Updates page. */
  selfhosted?: boolean;
  slack_ready: boolean;
  linear_ready: boolean;
  notion_ready: boolean;
  drive_ready: boolean;
}

/** What a chain drafts next once its pending cards are decided; each new card
 *  is approved on its own. */
export interface ActNext {
  reply: string;
  actions: ActCard[];
}

/** One proposed (or finished) write, as the Act page shows it. The payload
 *  is exactly what will be sent; approving sends back its hash. */
export interface ActCard {
  id: string;
  action: string;
  label: string;
  provider: string | null;
  /** Whose name the tool will show: "as you", or "via Handbook Actions, for you"
   *  where the tool records its own bot (Notion pages). */
  attribution: string | null;
  target: { kind: string; external_id: string; name: string; url: string | null };
  payload: { title?: string; body?: string; text?: string; details?: [string, string][] };
  /** The drafted words as shown and edited (a Slack post without the line
   *  naming who asked). Only these can be edited, never where it goes. */
  draft: { title?: string; body?: string };
  /** The person changed the model's draft before approving. */
  edited: boolean;
  payload_hash: string;
  status: "proposed" | "executing" | "succeeded" | "failed" | "unknown" | "rejected" | "expired";
  /** none | narrower: nobody new sees private content. wider | unknown: the
   *  person must tick the acknowledgement before Approve works. */
  exposure: "none" | "narrower" | "wider" | "unknown";
  acknowledged: boolean;
  /** Titles of the private documents the draft drew on. */
  sources: string[];
  audience_size: number | null;
  outsiders: number | null;
  result: { external_id?: string; url?: string | null; error?: string } | null;
  expires_at: string;
  created_at: string;
  user_email?: string | null;
}

/** What this person can draft now: the MCP tools turned on for servers they signed in to. */
export interface ActStatus {
  enabled: boolean;
  actions: { name: string; label: string; provider: string }[];
  recent?: ActCard[];
}

export interface SpaceAct {
  company: "off" | "on";
  enabled: boolean;
  can_change: boolean;
}

/** A tool the admin switched on, as a space's owner sees it: on unless they switched it off here. */
export interface SpaceTool {
  name: string;
  title: string;
  description: string;
  read_only: boolean;
  destructive: boolean;
  on: boolean;
}

export interface SpaceToolServer {
  id: string;
  name: string;
  group: string | null;
  group_name: string | null;
  brand: string | null;
  on: boolean;
  tools: SpaceTool[];
}

export interface AdminActions {
  enabled: boolean;
  block_wider: boolean;
  /** Slack DMs / Slack channels, each switched on apart. */
  surfaces: { name: string; label: string; enabled: boolean }[];
}

/** A tool of an MCP server an admin added. "lookup" runs while drafting, without a card. */
export interface McpTool {
  name: string;
  title: string;
  description: string;
  read_only: boolean;
  /** Deletes or can't be undone: never turned on by "Turn all on". */
  destructive: boolean;
  mode: "off" | "lookup" | "write";
}

export interface McpServerAdmin {
  id: string;
  name: string;
  url: string;
  auth: "none" | "oauth";
  enabled: boolean;
  /** Servers of one product (Google Workspace) share a row and a sign-in. */
  group: string | null;
  tools: McpTool[];
}

/** A connector's own MCP server, added in one click. */
export interface McpPreset {
  key: string;
  name: string;
  url: string | null;
  note: string;
  added: boolean;
  group?: string;
}

export interface McpServerMine {
  id: string;
  name: string;
  auth: "none" | "oauth";
  tools_on: number;
  connected: boolean;
  needs_reauth: boolean;
}

export interface MemberRecord {
  id: string;
  email: string;
  role: "admin" | "member";
  created_at: string;
}

export interface SyncChanges {
  connection_id: string;
  new_count: number;
  updated_count: number;
  removed_count: number;
  unchanged_count: number;
  remote_total: number;
  has_changes: boolean;
  /** Channels renamed since labels were stored. Apart from `has_changes`: a
   *  rename needs no sync, only fresh labels. */
  renamed?: { from: string; to: string }[];
}

export interface GitHubRepoRef {
  full_name: string;
  description: string | null;
  topics: string[];
}

export interface ConnectionSourceConfig {
  /** Drive: the first picked folder (older connections have only this). */
  folder_id?: string;
  /** Drive: every picked folder's name, joined. */
  folder_name?: string;
  /** Drive: every picked folder. */
  folders?: { id: string; name: string }[];
  installation_id?: string;
  /** GitHub: the installation's own settings page (organization or personal). */
  manage_url?: string;
  account_login?: string;
  repository_selection?: "all" | "selected";
  repos?: GitHubRepoRef[];
  channel_ids?: string[];
  channel_names?: Record<string, string>;
  /** Linear: the teams this connection reads. */
  team_ids?: string[];
  team_names?: Record<string, string>;
}

export interface SlackChannel {
  id: string;
  name: string;
  is_private: boolean;
  is_member: boolean;
}

export interface LinearTeam {
  id: string;
  key: string;
  name: string;
  private: boolean;
}

export interface SlackChannelMember {
  id: string;
  name: string;
  email: string;
  already_org_member: boolean;
  already_workspace_member: boolean;
}

export interface GitHubScopeResponse {
  connection_id: string;
  provider: "github";
  account_login: string;
  repository_selection: "all" | "selected";
  repo_count: number;
  repos: GitHubRepoRef[];
}

export interface ConnectionRecord {
  id: string;
  provider: "notion" | "google" | "github" | "slack" | "linear";
  external_workspace_name: string | null;
  created_at: string;
  source_config?: ConnectionSourceConfig | null;
  needs_reauth?: boolean;
  reauth_reason?: string | null;
  /** When the background sync last looked at this connection. */
  last_sync_at?: string | null;
}

/** The company's own Google or Slack app (Sources → Set up). */
export interface ConnectorApp {
  provider: "google" | "slack";
  configured: boolean;
  client_id: string | null;
  /** A self-hosted install's app from its settings; hosted Handbook has none. */
  server_app: boolean;
  redirect_uris: string[];
  /** Slack only: the app template, and a link that opens Slack with it filled in. */
  manifest?: string;
  create_url?: string;
}

/** Files whose sharing Google will not report, so they cannot be indexed.
 *  `null` when there are none. */
export interface SharingWarning {
  kind: "permissions";
  count: number;
  checked: number;
  files: string[];
  truncated: boolean;
  title: string;
  detail: string;
  fix: string;
}

export interface ConnectionConfigResponse {
  connection_id: string;
  provider: string;
  config: ConnectionSourceConfig;
  folder_changed?: boolean;
  channels_changed?: boolean;
  teams_changed?: boolean;
  documents_purged?: number;
  sharing?: SharingWarning | null;
}

export interface DriveFolder {
  id: string;
  name: string;
}

export interface JobRecord {
  id: string;
  connection_id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  doc_count: number | null;
  error: string | null;
  phase: string | null;
  total_documents: number | null;
  processed_documents: number;
  /** Files the last sync could not read the sharing of, so they were left out
   *  (new) or kept the viewers they already had (already indexed). */
  permission_unreadable_documents?: number;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface MagicLinkResponse {
  status: "sent" | "no_account";
  message: string;
  /** False on a self-hosted copy: its one company exists, others join by invite. */
  signup_enabled?: boolean;
  dev_link: string | null;
}

export interface SignupResponse {
  message: string;
}

export interface WorkspaceRecord {
  id: string;
  name: string;
  role: "owner" | "member";
  created_by: string | null;
}

/** Workspace detail + the same readiness shape as ``Me`` / ``GET /me``. */
export interface WorkspaceDetail extends WorkspaceRecord {
  has_connection: boolean;
  has_documents: boolean;
  sync_in_progress: boolean;
  latest_job_status: string | null;
  latest_doc_count: number | null;
  ready_to_ask: boolean;
  /** Whether THIS workspace's legacy "Docs" tab has content of its own (see `Me.policy_ready`). */
  policy_ready: boolean;
  /** THIS workspace's own GitHub connection only: an org-wide one must not offer
   *  members code they aren't scoped to read. */
  github_connected: boolean;
  /** Whether THIS workspace has its own ingested Slack threads (same rule as `Me.slack_ready`). */
  slack_ready: boolean;
  /** Whether THIS workspace has its own ingested Linear issues (same rule as `Me.linear_ready`). */
  linear_ready: boolean;
  /** Whether THIS workspace has its own ingested Notion pages (same rule as `Me.notion_ready`). */
  notion_ready: boolean;
  /** Whether THIS workspace has its own ingested Drive documents (same rule as `Me.drive_ready`). */
  drive_ready: boolean;
}

export interface WorkspaceMemberRecord {
  user_id: string;
  email: string;
  role: "owner" | "member";
  joined_at: string;
}

/** A recurring activity report the signed-in person owns. */
export interface SchedulerRecord {
  id: string;
  provider: string;
  frequency: "daily" | "weekly" | "monthly";
  /** The user's own standing instruction, re-applied on every run. */
  prompt: string;
  /** "active" while scheduled; "failed" once it gave up after repeated errors. */
  status: string;
  last_run_at: string | null;
  next_run_at: string;
  /** Why the most recent run failed, if it did. Cleared on the next success. */
  last_error: string | null;
  created_at: string;
  /** null = the company-wide connection; set = one space's own connection. */
  workspace_id: string | null;
  /** Resolved name for `workspace_id`, so a card can show it without a lookup. */
  workspace_name: string | null;
}

/** One generated report, as a row in "Your reports". */
export interface ReportRow {
  id: string;
  scheduler_id: string | null;
  provider: string;
  frequency: "daily" | "weekly" | "monthly";
  /** The standing request the report answers — used as its title. */
  title: string;
  /** The space it read, or null for company-wide. */
  space_name: string | null;
  item_count: number;
  /** Whether the notification email was accepted. The report is readable regardless. */
  delivered: boolean;
  window_start: string;
  window_end: string;
  created_at: string;
  /** All of this schedule's reports; the list holds only the latest few. */
  runs_total?: number | null;
}

/** A report plus its body. Only the detail route returns these three fields. */
export interface ReportDetail extends ReportRow {
  report_text: string;
  /** Activity the report was built from. `meta` is the who/where/when prefix,
   *  apart from `summary` so it can render small. Null on older reports. */
  items: { summary: string; url: string | null; meta?: string | null }[];
  notes: string[];
}

/** Only providers with an "activity since" feed (GitHub, Slack); a report on
 *  Notion/Drive would fail every cycle. */
export interface SchedulableConnection {
  id: string;
  provider: string;
  workspace_name: string | null;
  /** "org" = the company-wide connection; "workspace" = one space's own. */
  scope: "org" | "workspace";
  /** The space this connection belongs to, or null for the company-wide one. */
  space_id: string | null;
  space_name: string | null;
  /** What this connection can read (Slack channels, GitHub repos). Empty for
   *  Linear, which stores no subset. */
  topics: string[];
}

/** The company, or a space the person belongs to. `providers` is schedulable;
 *  `connected` is everything, so a space with nothing schedulable still shows. */
export interface SchedulerSpace {
  id: string | null;
  name: string;
  scope: "org" | "workspace";
  providers: string[];
  connected: string[];
}

export interface OrgModel {
  model: string;
  label: string;
  preset: string | null;
  preset_label: string | null;
  key_tail: string | null;
  checked_at: string | null;
  saved_at: string | null;
  /** The models an admin turned on: the chat menu. May be empty. */
  models: string[];
  /** Every chat model the key lists, on or off. */
  listed?: string[];
  /** At most this many can be in the chat menu (the server refuses more). */
  max_offered?: number;
}

/** Limits an admin sets on the company's own key, in tokens; 0 = no limit. */
export interface OrgLimits {
  person_tokens_per_minute: number;
  person_tokens_per_day: number;
  company_tokens_per_minute: number;
  company_tokens_per_day: number;
}

export interface ModelPreset {
  id: string;
  label: string;
  models_url: string;
}

/** How much of today's AI use is left (the ring beside the model menu). */
export type AiUsage =
  | { limited: false }
  | { limited: true; left: number; whose: "person" | "company"; retry_after: number };

export interface ModelChoice {
  id: string;
  /** "custom": on the company's own key. */
  backend?: string;
  label: string;
  note: string;
  /** Builds charts. `null` for the company's own model: not ours to judge,
   *  so Chart mode offers it with a note. */
  charts?: boolean | null;
}

// ---------------------------------------------------------------------------
// Charts drawn in chat
// ---------------------------------------------------------------------------

export type InsightPanel = {
  id: string;
  provider: string;
  title: string;
  chart: string;
  group_by: string | null;
  /** A second grouping from the query grammar; drawn as "group · split". */
  split_by?: string | null;
  unit: string;
  caveat: string;
  /** null means the panel failed; [] means it ran and there is nothing to
   *  show. Those need different copy, so they are different values. */
  points:
    | {
        bucket: string;
        group: string | null;
        /** A second dimension, only for charts that need two (a
         *  diverging bar is topic BY sentiment label). */
        series?: string | null;
        value: number;
      }[]
    | null;
  /** Facts only exist from the first sync after this shipped, so a chart
   *  whose axis starts on deploy day would read as if nobody worked before. */
  measured_since: string | null;
  /** One sentence on what each bar/point is ("Each bar adds up Salary for
   *  the rows of each Team. 10 rows, ₹266 lakh in total."). */
  explain?: string;
  /** What an empty value means per field in this tool ("Unassigned"). */
  blank_labels?: Record<string, string>;
  /** Unit per series, for a chart of two measures. */
  series_units?: Record<string, string>;
  /** Measures the question asked for that were not in the data. */
  missing?: string[];
  /** Set when the chart is a table from a document or upload: drawn in the
   *  document's order, never ranked. */
  table?: { id: string; name: string; document: string; origin: string; upload: boolean } | null;
  /** The rows the bars are made of: what, who, when, and where to open it.
   *  A number nobody can trace is a number nobody trusts. */
  details?: {
    subject?: string | null;
    actor?: string | null;
    state?: string | null;
    at?: string | null;
    url?: string | null;
    attrs?: Record<string, unknown>;
  }[];
};

export type Release = {
  version: string;
  date: string;
  security: boolean;
  manual_steps: boolean;
  notes: string[];
  notes_url: string | null;
};

export type UpdateInfo = {
  deployment: "cloud" | "selfhosted";
  current: string | null;
  latest: string | null;
  /** Newer releases, newest first. */
  newer: Release[];
  whats_new: Release | null;
  can_update: boolean;
  blocked_reason: string | null;
};

export type UpdateProgress = {
  state: "idle" | "running" | "done" | "failed" | "rolled_back";
  version: string | null;
  step: string | null;
  error: string | null;
};

export type Notification = {
  kind: "reauth" | "scope" | "injection" | "gap" | "update" | "reply" | "answer" | "duplicates";
  /** A reply: the turn it answers, so opening it marks it seen. */
  ref?: { conversation_id: string; turn_index: number };
  severity: "high" | "medium";
  provider: string;
  scope: string;
  title: string;
  detail: string;
  action: string;
  href: string;
};

/** One document in a group of copies (`/admin/organise`). */
export type DuplicateDocument = {
  id: string;
  title: string;
  provider: string;
  /** Link to the file in its tool, http(s) only, or null. */
  uri: string | null;
  last_modified: string | null;
  last_editor: string | null;
  /** Possibly outdated only: waiting on the file's owner first (null: the reviewer's). */
  waiting?: Waiting | null;
};

/** Cleanup asks a file's owner first; after 14 days (`escalated`) the admin is told too. */
export type Waiting = { owner: string; since: string; escalated: boolean; both?: boolean };

/** The owner's own file disagrees with a colleague's: only their side and who to
 * talk to. The colleague's file is never sent. */
export type ConflictNotice = { id: string; document: DuplicateDocument; lines: string[]; colleague: string };

/** Copies of one document: `duplicate` (each holds the other) or `contained`
 * (one is part of the other). `changed` pairs sentences that differ slightly. */
export type DuplicateGroup = {
  id: string;
  /** Most recently edited first. */
  documents: DuplicateDocument[];
  pairs: { a: string; b: string; verdict: "duplicate" | "contained"; changed: [string, string][] }[];
  waiting?: Waiting | null;
};

/** A group a copy was kept in (last 30 days): the others, each still in its tool until moved to Trash. */
export type DecidedGroup = {
  id: string;
  kept: string;
  /** An old version marked outdated: `kept` is the newer one. */
  outdated: boolean;
  /** The kept copy first. */
  documents: DuplicateDocument[];
};

/** Two different documents stating different figures. `conflicts`: each one's
 * sentence, `documents[0]`'s first, read from their current text. */
export type ConflictPair = {
  id: string;
  documents: DuplicateDocument[];
  conflicts: [string, string][];
  waiting?: Waiting | null;
};

/** An old version: `documents` is [older, newer], by the titles' years or versions. */
export type OutdatedPair = {
  id: string;
  /** [older, newer]. */
  documents: DuplicateDocument[];
  /** Sentences that changed, [as in the older, as in the newer]; may be empty. */
  changes: [string, string][];
  waiting?: Waiting | null;
};

export type RemovedFile = { provider: string; external_id: string; title: string | null; removed_at: string };

/** A file owner's own items (`/organise/mine`): no switch or kept list. */
export type MyOrganisePage = {
  connected: Record<string, boolean>;
  groups: DuplicateGroup[];
  conflicts: ConflictPair[];
  notices: ConflictNotice[];
  outdated: OutdatedPair[];
  stale: DuplicateDocument[];
};

export type OrganisePage = {
  enabled: boolean;
  company_enabled: boolean;
  /** Per tool: the reviewer signed in as themselves (needed to move files to Trash). */
  connected: Record<string, boolean>;
  decided: DecidedGroup[];
  groups: DuplicateGroup[];
  conflicts: ConflictPair[];
  /** Owner's page only: their files that disagree with a colleague's. */
  notices?: ConflictNotice[];
  outdated: OutdatedPair[];
  /** Possibly outdated: lone files not edited in a year and unused in answers for 90 days, oldest edit first. */
  stale: DuplicateDocument[];
  /** Groups holding a document this reviewer cannot open: counted, never named. */
  hidden: number;
  more: boolean;
  /** Files removed from Handbook only (still in their tool; sync skips them), newest first. */
  removed: RemovedFile[];
};
