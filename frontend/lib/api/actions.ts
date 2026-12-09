import { request, API_BASE_URL } from "./client";
import type { ActCard, ActNext, ActStatus, AdminActions, McpPreset, McpServerAdmin, McpServerMine, McpTool, SpaceAct, SpaceToolServer } from "./types";

export const actionsApi = {
  actStatus: () => request<ActStatus>("/act/status"),
  confirmAction: (id: string, payloadHash: string, acknowledged: boolean) =>
    request<{ action: ActCard; next?: ActNext | null }>(`/act/actions/${encodeURIComponent(id)}/confirm`, {
      method: "POST",
      // What comes next is streamed (``streamContinue``): it can outlast the proxy.
      body: JSON.stringify({ payload_hash: payloadHash, acknowledged, wait_for_next: false }),
    }),
  /** Ask the model to rework a pending draft's words; where it goes never changes. */
  reviseAction: (id: string, payloadHash: string, instruction: string, model?: string | null) =>
    request<{ action: ActCard }>(`/act/actions/${encodeURIComponent(id)}/revise`, {
      method: "POST",
      body: JSON.stringify({
        payload_hash: payloadHash,
        instruction,
        model: model && model !== "auto" ? model : null,
      }),
    }),
  editAction: (id: string, payloadHash: string, fields: { title?: string; body?: string }) =>
    request<{ action: ActCard }>(`/act/actions/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify({ payload_hash: payloadHash, fields }),
    }),
  /** Act in one space: whether it works there, and whether this person (its
   *  owner) may change it. Only within what the company allows. */
  spaceAct: (workspaceId: string) =>
    request<SpaceAct>(`/act/spaces/${encodeURIComponent(workspaceId)}`),
  setSpaceAct: (workspaceId: string, enabled: boolean) =>
    request<SpaceAct>(`/act/spaces/${encodeURIComponent(workspaceId)}`, {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    }),
  spaceTools: (workspaceId: string) =>
    request<{ servers: SpaceToolServer[] }>(`/act/spaces/${encodeURIComponent(workspaceId)}/tools`),
  /** ``tool`` null switches the whole server off or back on for this space. */
  setSpaceTool: (workspaceId: string, serverId: string, tool: string | null, enabled: boolean) =>
    request<{ servers: SpaceToolServer[] }>(`/act/spaces/${encodeURIComponent(workspaceId)}/tools`, {
      method: "PUT",
      body: JSON.stringify({ server_id: serverId, tool, enabled }),
    }),
  rejectAction: (id: string) =>
    request<{ action: ActCard; next?: ActNext | null }>(`/act/actions/${encodeURIComponent(id)}/reject?wait_for_next=false`, {
      method: "POST",
    }),
  adminActions: () => request<AdminActions>("/admin/actions"),
  setAdminAction: (name: string, enabled: boolean) =>
    request<{ name: string; enabled: boolean }>(`/admin/actions/${encodeURIComponent(name)}`, {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    }),
  adminMcp: () =>
    request<{ servers: McpServerAdmin[]; presets: McpPreset[]; sign_in_ready: boolean }>("/admin/mcp"),
  /** Add a connector by its preset key, or any server by name and address. */
  addMcpServer: (server: { preset: string } | { name: string; url: string }) =>
    request<McpServerAdmin>("/admin/mcp", { method: "POST", body: JSON.stringify(server) }),
  /** "all": reads as lookups, every write as a write (each approved on a card). */
  setMcpModes: (id: string, choice: "all" | "off") =>
    request<McpServerAdmin>(`/admin/mcp/${encodeURIComponent(id)}/tools`, {
      method: "PUT",
      body: JSON.stringify({ choice }),
    }),
  refreshMcpServer: (id: string) =>
    request<McpServerAdmin>(`/admin/mcp/${encodeURIComponent(id)}/refresh`, { method: "POST" }),
  setMcpToolMode: (id: string, tool: string, mode: McpTool["mode"]) =>
    request<McpTool>(`/admin/mcp/${encodeURIComponent(id)}/tools/${encodeURIComponent(tool)}`, {
      method: "PUT",
      body: JSON.stringify({ mode }),
    }),
  setMcpServerEnabled: (id: string, enabled: boolean) =>
    request<{ id: string; enabled: boolean }>(`/admin/mcp/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    }),
  deleteMcpServer: (id: string) =>
    request<{ deleted: boolean }>(`/admin/mcp/${encodeURIComponent(id)}`, { method: "DELETE" }),
  myMcp: () => request<{ servers: McpServerMine[] }>("/act/mcp"),
  mcpConnectUrl: (id: string) => `${API_BASE_URL}/act/mcp/${encodeURIComponent(id)}/connect`,
  disconnectMcp: (id: string) =>
    request<{ deleted: boolean }>(`/act/mcp/${encodeURIComponent(id)}/connection`, { method: "DELETE" }),
};
