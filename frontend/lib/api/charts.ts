import { request } from "./client";
import type { ConnectorFreshness, InsightAskResult, InsightDashboard, InsightPin, InsightScope } from "./types";

export const chartsApi = {
  // Charts. `scope` is a workspace id or omitted for the company; a space the
  // caller is not in is 403, never an empty chart.
  listInsightScopes: () =>
    request<{ scopes: InsightScope[] }>("/insights/scopes").then((r) => r.scopes),
  getInsightDashboard: (scope: string | null, period: string) =>
    request<InsightDashboard>(
      `/insights/dashboard?period=${encodeURIComponent(period)}` +
        (scope ? `&scope=${encodeURIComponent(scope)}` : "")
    ),
  // The model fills a spec; it never writes SQL or emits a number.
  askForChart: (question: string, scope: string | null) =>
    request<InsightAskResult>("/insights/ask", {
      method: "POST",
      body: JSON.stringify({ question, scope }),
    }),
  listInsightPins: () =>
    request<{ pins: InsightPin[] }>("/insights/pins").then((r) => r.pins),
  pinChart: (
    metric: string,
    groupBy: string | null,
    period: string,
    scope: string | null
  ) =>
    request<{ id: string | null }>("/insights/pins", {
      method: "POST",
      body: JSON.stringify({ metric, group_by: groupBy, period, scope }),
    }),
  unpinChart: (pinId: string) =>
    request<void>(`/insights/pins/${pinId}`, { method: "DELETE" }),
  getConnectorFreshness: (scope: string | null) =>
    request<{ connectors: ConnectorFreshness[] }>(
      `/insights/freshness${scope ? `?scope=${encodeURIComponent(scope)}` : ""}`
    ).then((r) => r.connectors),
};
