import { API_BASE_URL, request } from "./client";
import type { ConnectionConfigResponse, ConnectionRecord, ConnectorApp, DriveFolder, GapTopic, GitHubScopeResponse, OrganisePage, JobRecord, LinearTeam, MemberRecord, ModelPreset, OrgLimits, OrgModel, SlackChannel, SyncChanges, UpdateInfo, UpdateProgress } from "./types";

export const adminApi = {
  listMembers: () => request<MemberRecord[]>("/admin/members"),
  inviteMember: (email: string) =>
    request<{ id: string; email: string; role: string; dev_link?: string | null }>(
      "/admin/members",
      {
        method: "POST",
        body: JSON.stringify({ email }),
      }
    ),
  promoteMember: (userId: string) =>
    request<{ id: string; email: string; role: string }>(`/admin/members/${userId}/promote`, {
      method: "POST",
    }),
  demoteMember: (userId: string) =>
    request<{ id: string; email: string; role: string }>(`/admin/members/${userId}/demote`, {
      method: "POST",
    }),
  removeMember: (userId: string) =>
    request<{ status: string; user_id: string }>(`/admin/members/${userId}`, {
      method: "DELETE",
    }),

  listConnections: () => request<ConnectionRecord[]>("/admin/connections"),
  listConnectorApps: () =>
    request<{ google: ConnectorApp; slack: ConnectorApp }>("/admin/connector-apps"),
  saveConnectorApp: (
    provider: "google" | "slack",
    keys: { client_id: string; client_secret: string; signing_secret: string | null }
  ) =>
    request<ConnectorApp>(`/admin/connector-apps/${provider}`, {
      method: "PUT",
      body: JSON.stringify(keys),
    }),
  searchConnectionDriveFolders: (connectionId: string, q: string) =>
    request<{ folders: DriveFolder[] }>(
      `/admin/connections/${connectionId}/drive-folders?q=${encodeURIComponent(q)}`
    ),
  /** Drive: the whole list of folders to sync (links or ids); one left out is dropped. */
  setConnectionConfig: (connectionId: string, folders: string[]) =>
    request<ConnectionConfigResponse>(`/admin/connections/${connectionId}/config`, {
      method: "PUT",
      body: JSON.stringify({ folder_urls: folders }),
    }),
  listConnectionSlackChannels: (connectionId: string) =>
    request<{ channels: SlackChannel[] }>(
      `/admin/connections/${connectionId}/slack-channels`
    ),
  setConnectionSlackChannels: (connectionId: string, channelIds: string[]) =>
    request<ConnectionConfigResponse>(`/admin/connections/${connectionId}/config`, {
      method: "PUT",
      body: JSON.stringify({ channel_ids: channelIds }),
    }),
  /** Linear teams for the picker; `workspaceId` reads that space's connection. */
  listLinearTeams: (connectionId: string, workspaceId?: string) =>
    request<{ teams: LinearTeam[] }>(
      workspaceId
        ? `/workspaces/${workspaceId}/connections/${connectionId}/linear-teams`
        : `/admin/connections/${connectionId}/linear-teams`
    ),
  setLinearTeams: (connectionId: string, teamIds: string[], workspaceId?: string) =>
    request<ConnectionConfigResponse>(
      workspaceId
        ? `/workspaces/${workspaceId}/connections/${connectionId}/config`
        : `/admin/connections/${connectionId}/config`,
      { method: "PUT", body: JSON.stringify({ team_ids: teamIds }) }
    ),
  getOrgModel: () => request<{ model: OrgModel | null }>("/admin/llm-model"),
  getUpdates: () => request<UpdateInfo>("/admin/updates"),
  startUpdate: (version: string) =>
    request<UpdateProgress>("/admin/updates", {
      method: "POST",
      body: JSON.stringify({ version }),
    }),
  getUpdateProgress: () => request<UpdateProgress>("/admin/updates/progress"),
  listModelPresets: () =>
    request<{ presets: ModelPreset[] }>("/admin/llm-model/presets"),
  /** Checks the key and saves every chat model it lists (a blank key means the
   *  saved one). `type_ids` (nothing saved): the provider has no list. */
  saveOrgModel: (preset: string, apiKey: string, models: string[] = []) =>
    request<{ model: OrgModel | null; type_ids?: string }>("/admin/llm-model", {
      method: "PUT",
      body: JSON.stringify({ preset, models, api_key: apiKey }),
    }),
  setOfferedModels: (offered: string[]) =>
    request<{ model: OrgModel | null }>("/admin/llm-model/offered", {
      method: "PUT",
      body: JSON.stringify({ offered }),
    }),
  deleteOrgModel: () =>
    request<void>("/admin/llm-model", { method: "DELETE" }),
  getOrgLimits: () => request<{ limits: OrgLimits }>("/admin/llm-model/limits"),
  saveOrgLimits: (limits: OrgLimits) =>
    request<{ limits: OrgLimits }>("/admin/llm-model/limits", {
      method: "PUT",
      body: JSON.stringify(limits),
    }),

  checkConnectionHealth: (connectionId: string) =>
    request<{ connection_id: string; provider: string; status: string; needs_reauth: boolean }>(
      `/admin/connections/${connectionId}/health`
    ),
  refreshConnectionScope: (connectionId: string) =>
    request<GitHubScopeResponse>(`/admin/connections/${connectionId}/refresh-scope`, {
      method: "POST",
    }),
  checkConnectionChanges: (connectionId: string) =>
    request<SyncChanges>(`/admin/connections/${connectionId}/changes`),
  triggerIngest: (connectionId: string) =>
    request<{ job_id: string; status: string }>(`/admin/connections/${connectionId}/ingest`, {
      method: "POST",
    }),
  disconnectConnection: (connectionId: string) =>
    request<{ status: string; provider: string; documents_purged: number }>(
      `/admin/connections/${connectionId}`,
      { method: "DELETE" }
    ),

  listJobs: () => request<JobRecord[]>("/admin/jobs"),
  getJob: (jobId: string) => request<JobRecord>(`/admin/jobs/${jobId}`),

  /** In-chat attachments. Extracted text only — the uploaded bytes never
   *  leave the request, so there is no URL to share and nothing to expire. */
  gapTopics: (workspaceId?: string | null) =>
    request<{ topics: GapTopic[] }>(
      workspaceId ? `/workspaces/${encodeURIComponent(workspaceId)}/feedback` : "/admin/feedback",
    ),

  markTopicHandled: (topicId: string, workspaceId?: string | null) =>
    request<{ id: string; handled: boolean }>(
      `${workspaceId ? `/workspaces/${encodeURIComponent(workspaceId)}/feedback` : "/admin/feedback"}/topics/${encodeURIComponent(topicId)}/handled`,
      { method: "POST" },
    ),

  /** Organise duplicates: company-wide for an admin, a space's for its owner. */
  organise: (workspaceId?: string | null) => request<OrganisePage>(organiseBase(workspaceId)),
  setOrganise: (enabled: boolean, workspaceId?: string | null) =>
    request<{ enabled: boolean; company_enabled: boolean }>(organiseBase(workspaceId), {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    }),
  dismissDuplicates: (documents: string[], workspaceId?: string | null) =>
    request<{ decided: number }>(`${organiseBase(workspaceId)}/dismiss`, {
      method: "POST",
      body: JSON.stringify({ documents }),
    }),
  /** Move ONE document the reviewer said Yes to into its tool's Trash. */
  removeDocument: (document: string, workspaceId?: string | null) =>
    request<{ removed: boolean; title: string }>(`${organiseBase(workspaceId)}/remove`, {
      method: "POST",
      body: JSON.stringify({ document }),
    }),
  /** A possibly outdated file is still right: not listed again for a year. */
  stillCurrent: (document: string, workspaceId?: string | null) =>
    request<{ decided: number }>(`${organiseBase(workspaceId)}/still-current`, {
      method: "POST",
      body: JSON.stringify({ document }),
    }),
  /** A full-page navigation: the tool's sign-in as yourself, then back to Cleanup. */
  organiseConnectUrl: (tool: string, workspaceId?: string | null) =>
    `${API_BASE_URL}/organise/${tool}/connect${workspaceId && workspaceId !== MINE ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ""}`,
  /** Forget ONE file in Handbook only; it stays in its tool and sync skips it. */
  removeFromHandbook: (document: string, workspaceId?: string | null) =>
    request<{ removed: boolean; title: string }>(`${organiseBase(workspaceId)}/remove-from-handbook`, {
      method: "POST",
      body: JSON.stringify({ document }),
    }),
  /** Undo a removal from Handbook: the next sync brings the file back. */
  restoreRemoved: (provider: string, external_id: string, workspaceId?: string | null) =>
    request<{ restored: boolean }>(`${organiseBase(workspaceId)}/restore`, {
      method: "POST",
      body: JSON.stringify({ provider, external_id }),
    }),
  keepDuplicate: (documents: string[], keep: string, workspaceId?: string | null) =>
    request<{ decided: number }>(`${organiseBase(workspaceId)}/keep`, {
      method: "POST",
      body: JSON.stringify({ documents, keep }),
    }),
};

/** In place of a workspace id: the signed-in person's own files (`/organise/mine`). */
export const MINE = "mine";

function organiseBase(workspaceId?: string | null) {
  if (workspaceId === MINE) return "/organise/mine";
  return workspaceId ? `/workspaces/${encodeURIComponent(workspaceId)}/organise` : "/admin/organise";
}
