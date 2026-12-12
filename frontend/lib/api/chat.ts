import { request, API_BASE_URL, ApiError, parseApiDetail } from "./client";
import { apiFetch } from "../serverWake";
import type { AiUsage, Attachment, ConversationSummary, ConversationTurn, FeedbackReason, ModelChoice, UploadResult } from "./types";

export const chatApi = {
  listAttachments: (conversationId: string, workspaceId?: string | null) => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : "";
    return request<{ attachments: Attachment[] }>(
      `/chat/conversations/${conversationId}/attachments${q}`,
    );
  },

  /** Not `request()`: multipart needs the browser to set Content-Type (with
   *  its boundary). */
  submitFeedback: (input: {
    conversationId: string;
    question: string;
    rating: 1 | -1;
    answer?: string | null;
    resolvedQuestion?: string | null;
    agent?: string | null;
    reason?: FeedbackReason | null;
    comment?: string | null;
    workspaceId?: string | null;
  }) =>
    request<{ id: string; rating: number }>("/chat/feedback", {
      method: "POST",
      body: JSON.stringify({
        conversation_id: input.conversationId,
        question: input.question,
        rating: input.rating,
        answer: input.answer ?? null,
        resolved_question: input.resolvedQuestion ?? null,
        agent: input.agent ?? null,
        reason: input.reason ?? null,
        comment: input.comment ?? null,
        ...(input.workspaceId ? { workspace_id: input.workspaceId } : {}),
      }),
    }),

  uploadAttachments: async (
    conversationId: string,
    files: File[],
    workspaceId?: string | null,
  ): Promise<UploadResult> => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : "";
    const form = new FormData();
    // One request: the server accepts what it can and names what it refused.
    for (const file of files) form.append("file", file);
    const response = await apiFetch(
      `${API_BASE_URL}/chat/conversations/${conversationId}/attachments${q}`,
      { method: "POST", credentials: "include", body: form },
    );
    if (!response.ok) {
      const body = await response.json().catch(() => ({ detail: response.statusText }));
      const parsed = parseApiDetail(body.detail ?? body);
      throw new ApiError(response.status, parsed.message, parsed.code);
    }
    return response.json() as Promise<UploadResult>;
  },

  deleteAttachment: (
    conversationId: string,
    attachmentId: string,
    workspaceId?: string | null,
  ) => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : "";
    return request<{ deleted: boolean }>(
      `/chat/conversations/${conversationId}/attachments/${attachmentId}${q}`,
      { method: "DELETE" },
    );
  },

  /** Every surviving chat in this scope — retention is the only limit, so
   *  there is nothing alive but off the end of the list. */
  listConversations: (workspaceId?: string | null) => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : "";
    return request<{
      retention_days: number;
      conversations: ConversationSummary[];
    }>(`/chat/conversations${q}`);
  },

  /** The FULL transcript — possible because the summary fold marks turns as
   *  folded instead of deleting them. */
  getConversation: (conversationId: string, workspaceId?: string | null) => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : "";
    return request<{ conversation_id: string; turns: ConversationTurn[] }>(
      `/chat/conversations/${conversationId}${q}`,
    );
  },

  deleteConversation: (conversationId: string, workspaceId?: string | null) => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : "";
    return request<{ deleted: boolean }>(`/chat/conversations/${conversationId}${q}`, {
      method: "DELETE",
    });
  },

  updateConversation: (
    conversationId: string,
    change: { title?: string | null; pinned?: boolean },
    workspaceId?: string | null,
  ) => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : "";
    return request<{ updated: boolean }>(`/chat/conversations/${conversationId}${q}`, {
      method: "PATCH",
      body: JSON.stringify(change),
    });
  },

  createConversation: (workspaceId?: string | null) =>
    request<{ conversation_id: string }>("/chat/conversations", {
      method: "POST",
      body: JSON.stringify(workspaceId ? { workspace_id: workspaceId } : {}),
    }),

  /** Starter chips across EVERY connected source (no `agent`): Ask is one box.
   *  `sources` names the providers that contributed. */
  chatSuggestions: (workspaceId?: string | null) => {
    const params = new URLSearchParams();
    if (workspaceId) params.set("workspace_id", workspaceId);
    const query = params.toString();
    return request<{
      agent: string | null;
      sources: string[];
      questions: string[];
      /** Combined view only: the connector each question came from. */
      deep_questions?: string[];
      question_sources?: Record<string, string>;
    }>(`/chat/suggestions${query ? `?${query}` : ""}`);
  },

  /** Chart mode's starters, built by the server from the metrics and fields
   *  this scope actually has -- never copy written into the page. */
  chartStarters: (workspaceId?: string | null, conversationId?: string | null) => {
    const params = new URLSearchParams();
    if (workspaceId) params.set("workspace_id", workspaceId);
    // Starters from the files uploaded to this chat lead the list.
    if (conversationId) params.set("conversation_id", conversationId);
    const q = params.toString();
    return request<{ questions: string[] }>(`/chat/chart-starters${q ? `?${q}` : ""}`);
  },

  chatUsage: (model: string) =>
    request<AiUsage>(`/chat/usage?model=${encodeURIComponent(model)}`),
  chatUploads: () => request<{ enabled: boolean; message: string }>("/chat/uploads"),
  chatModels: () =>
    request<{
      default: string;
      default_label: string;
      models: ModelChoice[];
      /** What the menu starts on: their own model, else the company's, else the default. */
      preferred?: string;
      /** False when Handbook offers no model of its own: no "Default" option. */
      default_available?: boolean;
    }>(
      "/chat/models",
    ),

};
