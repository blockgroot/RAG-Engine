import { request } from "./client";
import type { ReportDetail, ReportRow, SchedulableConnection, SchedulerRecord, SchedulerSpace, SetupChatMessage, SetupChatResponse } from "./types";

export const reportsApi = {
  // Scheduled reports: scoped server-side to the caller's own user_id.
  listSchedulers: () =>
    request<{ schedulers: SchedulerRecord[] }>("/schedulers").then((r) => r.schedulers),
  listSchedulableConnections: () =>
    request<{ connections: SchedulableConnection[]; spaces: SchedulerSpace[] }>(
      "/schedulers/connections"
    ),
  /** No provider: the server classifies it from the prompt. */
  createScheduler: (
    frequency: string,
    prompt: string,
    workspaceId: string | null = null
  ) =>
    request<SchedulerRecord>("/schedulers", {
      method: "POST",
      body: JSON.stringify({
        frequency,
        prompt,
        workspace_id: workspaceId,
      }),
    }),
  updateScheduler: (
    schedulerId: string,
    changes: { frequency?: string; prompt?: string }
  ) =>
    request<SchedulerRecord>(`/schedulers/${schedulerId}`, {
      method: "PATCH",
      body: JSON.stringify(changes),
    }),
  deleteScheduler: (schedulerId: string) =>
    request<void>(`/schedulers/${schedulerId}`, { method: "DELETE" }),
  listReports: () =>
    request<{ reports: ReportRow[] }>("/schedulers/reports").then((r) => r.reports),
  getReport: (reportId: string) =>
    request<ReportDetail>(`/schedulers/reports/${reportId}`),
  /** Every run of this report's schedule, newest first (``truncated``: cut at the cap). */
  listReportRuns: (reportId: string) =>
    request<{ runs: { id: string; created_at: string }[]; truncated: boolean }>(
      `/schedulers/reports/${reportId}/runs`,
    ),
  /** Send the whole conversation each turn — the endpoint is stateless. */
  schedulerSetupChat: (messages: SetupChatMessage[]) =>
    request<SetupChatResponse>("/schedulers/setup-chat", {
      method: "POST",
      body: JSON.stringify({ messages }),
    }),
};
