import { request, API_BASE_URL } from "./client";
import type { AskFriendAnswer, AskFriendInput, AskFriendPerson, AskFriendReplyPage, AskFriendSent, AskFriendSlack, Notification } from "./types";

function askFriendBody(input: AskFriendInput) {
  return {
    conversation_id: input.conversationId,
    question: input.question,
    recipient_user_id: input.recipientUserId,
    workspace_id: input.workspaceId ?? null,
    ...(typeof input.turnIndex === "number" ? { turn_index: input.turnIndex } : {}),
  };
}

export const askFriendApi = {
  askFriendPeople: (workspaceId?: string | null) =>
    request<{ people: AskFriendPerson[] }>(
      `/ask-friend/people${workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ""}`,
    ),
  askFriendCheck: (input: AskFriendInput) =>
    request<{ needs_approval: boolean; slack: AskFriendSlack }>("/ask-friend/check", {
      method: "POST",
      body: JSON.stringify(askFriendBody(input)),
    }),
  /** The note the asker checks (and may edit) before it is sent as them. */
  askFriendDraft: (input: AskFriendInput & { model?: string | null; confirmResend?: boolean }) =>
    request<{ note: string; question: string }>("/ask-friend/draft", {
      method: "POST",
      body: JSON.stringify({
        ...askFriendBody(input),
        ...(input.confirmResend ? { confirm_resend: true } : {}),
        model: input.model && input.model !== "auto" ? input.model : null,
      }),
    }),
  askFriendSend: (input: AskFriendInput & {
    via: "slack" | "email"; note: string; approvePrivate: boolean; confirmResend?: boolean;
  }) =>
    request<{ sent: AskFriendSent }>("/ask-friend/send", {
      method: "POST",
      body: JSON.stringify({
        ...askFriendBody(input),
        via: input.via,
        note: input.note,
        approve_private: input.approvePrivate,
        ...(input.confirmResend ? { confirm_resend: true } : {}),
      }),
    }),
  /** The asker opened a colleague's reply: it leaves the bell. */
  askFriendSeen: (conversationId: string, turnIndex: number) =>
    request<{ ok: boolean }>("/ask-friend/seen", {
      method: "POST",
      body: JSON.stringify({ conversation_id: conversationId, turn_index: turnIndex }),
    }),
  /** The bell's Ask a friend lines alone (polled each minute). */
  askFriendReplies: () => request<{ items: Notification[] }>("/ask-friend/replies"),
  askFriendSlack: () => request<{ connected: boolean }>("/ask-friend/slack"),
  askFriendSlackDisconnect: () =>
    request<{ deleted: boolean }>("/ask-friend/slack", { method: "DELETE" }),
  /** Opened in a new tab: Slack's sign-in, back to the Account page. */
  askFriendSlackConnectUrl: () => `${API_BASE_URL}/ask-friend/slack/connect`,
  /** An email note's answer page, for the colleague it went to. */
  askFriendReply: (conversationId: string, turnIndex: number) =>
    request<AskFriendReplyPage>(`/ask-friend/reply/${encodeURIComponent(conversationId)}/${turnIndex}`),
  askFriendReplyAnswer: (conversationId: string, turnIndex: number, answer: string, share: boolean) =>
    request<{ answered: boolean; shared: boolean }>(
      `/ask-friend/reply/${encodeURIComponent(conversationId)}/${turnIndex}`,
      { method: "POST", body: JSON.stringify({ answer, share }) },
    ),
  askFriendAnswer: (id: string) => request<AskFriendAnswer>(`/ask-friend/answers/${encodeURIComponent(id)}`),
  askFriendAnswerDecide: (id: string, share: boolean) =>
    request<{ status: string }>(`/ask-friend/answers/${encodeURIComponent(id)}/decide`, {
      method: "POST", body: JSON.stringify({ share }),
    }),
  /** Suggested and live answers for the approver: the company (admin) or a space (owner). */
  reviewAnswers: (workspaceId?: string | null) =>
    request<{ answers: AskFriendAnswer[] }>(workspaceId ? `/workspaces/${workspaceId}/answers` : "/admin/answers"),
  approveAnswer: (id: string, body: { answer?: string; replace?: boolean; files?: boolean }, workspaceId?: string | null) =>
    request<{ status: string; replaced: boolean }>(
      `${workspaceId ? `/workspaces/${workspaceId}` : "/admin"}/answers/${encodeURIComponent(id)}/approve`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  rejectAnswer: (id: string, workspaceId?: string | null) =>
    request<{ status: string }>(
      `${workspaceId ? `/workspaces/${workspaceId}` : "/admin"}/answers/${encodeURIComponent(id)}/reject`,
      { method: "POST" },
    ),
  removeAnswer: (id: string, workspaceId?: string | null) =>
    request<{ status: string }>(
      `${workspaceId ? `/workspaces/${workspaceId}` : "/admin"}/answers/${encodeURIComponent(id)}`,
      { method: "DELETE" },
    ),
};
