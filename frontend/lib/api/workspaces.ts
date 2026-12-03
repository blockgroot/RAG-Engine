import { request, API_BASE_URL } from "./client";
import type { ConnectionConfigResponse, ConnectionRecord, DriveFolder, GitHubScopeResponse, JobRecord, SlackChannel, SlackChannelMember, SyncChanges, WorkspaceDetail, WorkspaceMemberRecord, WorkspaceRecord } from "./types";

export const workspacesApi = {
  listWorkspaces: () => request<WorkspaceRecord[]>("/workspaces"),
  getWorkspace: (workspaceId: string) =>
    request<WorkspaceDetail>(`/workspaces/${workspaceId}`),
  createWorkspace: (name: string) =>
    request<WorkspaceRecord>("/workspaces", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),
  deleteWorkspace: (workspaceId: string) =>
    request<{ status: string; workspace_id: string }>(`/workspaces/${workspaceId}`, {
      method: "DELETE",
    }),
  listWorkspaceMembers: (workspaceId: string) =>
    request<WorkspaceMemberRecord[]>(`/workspaces/${workspaceId}/members`),
  inviteWorkspaceMember: (workspaceId: string, email: string) =>
    request<{ status: string; email: string }>(`/workspaces/${workspaceId}/members`, {
      method: "POST",
      body: JSON.stringify({ email }),
    }),
  makeWorkspaceOwner: (workspaceId: string, userId: string) =>
    request<{ status: string; user_id: string }>(
      `/workspaces/${workspaceId}/members/${userId}/make-owner`,
      { method: "POST" }
    ),
  removeWorkspaceMember: (workspaceId: string, userId: string) =>
    request<{ status: string; user_id: string }>(
      `/workspaces/${workspaceId}/members/${userId}`,
      { method: "DELETE" }
    ),
  resendWorkspaceInvite: (workspaceId: string, userId: string) =>
    request<{ status: string; email: string }>(
      `/workspaces/${workspaceId}/members/${userId}/resend-invite`,
      { method: "POST" }
    ),
  listWorkspaceConnections: (workspaceId: string) =>
    request<ConnectionRecord[]>(`/workspaces/${workspaceId}/connections`),
  searchWorkspaceConnectionDriveFolders: (workspaceId: string, connectionId: string, q: string) =>
    request<{ folders: DriveFolder[] }>(
      `/workspaces/${workspaceId}/connections/${connectionId}/drive-folders?q=${encodeURIComponent(q)}`
    ),
  setWorkspaceConnectionConfig: (workspaceId: string, connectionId: string, folderUrl: string) =>
    request<ConnectionConfigResponse>(
      `/workspaces/${workspaceId}/connections/${connectionId}/config`,
      { method: "PUT", body: JSON.stringify({ folder_url: folderUrl }) }
    ),
  listWorkspaceConnectionSlackChannels: (workspaceId: string, connectionId: string) =>
    request<{ channels: SlackChannel[] }>(
      `/workspaces/${workspaceId}/connections/${connectionId}/slack-channels`
    ),
  setWorkspaceConnectionSlackChannels: (
    workspaceId: string,
    connectionId: string,
    channelIds: string[]
  ) =>
    request<ConnectionConfigResponse>(
      `/workspaces/${workspaceId}/connections/${connectionId}/config`,
      { method: "PUT", body: JSON.stringify({ channel_ids: channelIds }) }
    ),
  listWorkspaceSlackChannelMembers: (workspaceId: string, connectionId: string, channelId: string) =>
    request<{ members: SlackChannelMember[] }>(
      `/workspaces/${workspaceId}/connections/${connectionId}/slack-channels/${channelId}/members`
    ),
  inviteWorkspaceSlackChannelMembers: (
    workspaceId: string,
    connectionId: string,
    channelId: string,
    emails: string[]
  ) =>
    request<{ invited: string[]; skipped_not_org_member: string[] }>(
      `/workspaces/${workspaceId}/connections/${connectionId}/slack-channels/${channelId}/invite-members`,
      { method: "POST", body: JSON.stringify({ emails }) }
    ),
  checkWorkspaceConnectionHealth: (workspaceId: string, connectionId: string) =>
    request<{ connection_id: string; provider: string; status: string; needs_reauth: boolean }>(
      `/workspaces/${workspaceId}/connections/${connectionId}/health`
    ),
  refreshWorkspaceConnectionScope: (workspaceId: string, connectionId: string) =>
    request<GitHubScopeResponse>(
      `/workspaces/${workspaceId}/connections/${connectionId}/refresh-scope`,
      { method: "POST" }
    ),
  checkWorkspaceConnectionChanges: (workspaceId: string, connectionId: string) =>
    request<SyncChanges>(`/workspaces/${workspaceId}/connections/${connectionId}/changes`),
  triggerWorkspaceIngest: (workspaceId: string, connectionId: string) =>
    request<{ job_id: string; status: string }>(
      `/workspaces/${workspaceId}/connections/${connectionId}/ingest`,
      { method: "POST" }
    ),
  disconnectWorkspaceConnection: (workspaceId: string, connectionId: string) =>
    request<{ status: string; provider: string; documents_purged: number }>(
      `/workspaces/${workspaceId}/connections/${connectionId}`,
      { method: "DELETE" }
    ),
  listWorkspaceJobs: (workspaceId: string) =>
    request<JobRecord[]>(`/workspaces/${workspaceId}/jobs`),
  getWorkspaceJob: (workspaceId: string, jobId: string) =>
    request<JobRecord>(`/workspaces/${workspaceId}/jobs/${jobId}`),
  workspaceConnectorApps: (workspaceId: string) =>
    request<{ google: boolean; slack: boolean }>(`/workspaces/${workspaceId}/connector-apps`),

  connectWorkspaceUrl: (workspaceId: string, provider: string) =>
    `${API_BASE_URL}/auth/${provider}/authorize?workspace_id=${workspaceId}`,

};
