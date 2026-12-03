import { request } from "./client";
import type { ConnectionConfigResponse, ConnectionRecord, ConnectorApp, DriveFolder, FormsSelection, GapTopic, GitHubScopeResponse, JobRecord, LinearTeam, MemberRecord, ModelPreset, OrgLimits, OrgModel, SlackChannel, SyncChanges, UpdateInfo, UpdateProgress } from "./types";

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
  revokeMemberSessions: (userId: string) =>
    request<{ status: string; user_id: string }>(`/admin/members/${userId}/revoke-sessions`, {
      method: "POST",
    }),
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
  getConnectionConfig: (connectionId: string) =>
    request<ConnectionConfigResponse>(`/admin/connections/${connectionId}/config`),
  searchConnectionDriveFolders: (connectionId: string, q: string) =>
    request<{ folders: DriveFolder[] }>(
      `/admin/connections/${connectionId}/drive-folders?q=${encodeURIComponent(q)}`
    ),
  setConnectionConfig: (connectionId: string, folderUrl: string) =>
    request<ConnectionConfigResponse>(`/admin/connections/${connectionId}/config`, {
      method: "PUT",
      body: JSON.stringify({ folder_url: folderUrl }),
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
  // Forms sentiment. `enabled` (GOOGLE_FORMS_ENABLED) is reported, not 404'd,
  // so the picker can say it is off.
  listConnectionForms: (connectionId: string) =>
    request<FormsSelection>(`/admin/connections/${connectionId}/forms`),
  setConnectionForms: (connectionId: string, formIds: string[]) =>
    request<{ selected: string[] }>(`/admin/connections/${connectionId}/forms`, {
      method: "PUT",
      body: JSON.stringify({ form_ids: formIds }),
    }),
  listWorkspaceConnectionForms: (workspaceId: string, connectionId: string) =>
    request<FormsSelection>(
      `/workspaces/${workspaceId}/connections/${connectionId}/forms`
    ),
  setWorkspaceConnectionForms: (
    workspaceId: string,
    connectionId: string,
    formIds: string[]
  ) =>
    request<{ selected: string[] }>(
      `/workspaces/${workspaceId}/connections/${connectionId}/forms`,
      { method: "PUT", body: JSON.stringify({ form_ids: formIds }) }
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

};
