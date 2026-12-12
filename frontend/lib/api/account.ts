import { request, API_BASE_URL } from "./client";
import type { LinkedIdentities, MagicLinkResponse, Me, ModelPreset, Notification, OwnLimits, OwnModel, PersonalMemory, SignInEmails, SignupResponse } from "./types";

export const accountApi = {
  signup: (email: string, companyName: string) =>
    request<SignupResponse>("/auth/signup", {
      method: "POST",
      body: JSON.stringify({ email, company_name: companyName }),
    }),

  requestMagicLink: (email: string) =>
    request<MagicLinkResponse>("/auth/magic-link", {
      method: "POST",
      body: JSON.stringify({ email }),
    }),

  me: () => request<Me>("/me"),
  notifications: () =>
    request<{ items: Notification[]; count: number }>("/notifications"),

  /** Ask a friend: people in the chat's scope (the asker left out). */
  logout: () =>
    request<{ status: string }>("/auth/logout", { method: "POST" }),

  connectUrl: (provider: string) => `${API_BASE_URL}/auth/${provider}/authorize`,

  githubInstallPending: (token: string) =>
    request<{
      scope: "org" | "workspace";
      workspace_id: string | null;
      installations: Array<{
        id: string;
        login: string;
        account_type: string;
        available: boolean;
        unavailable_reason: string | null;
      }>;
      hint: string;
      install_another_url: string;
      switch_account_url: string;
    }>(`/auth/github/installations/pending/${encodeURIComponent(token)}`),

  chooseGitHubInstall: (token: string, installationId: string) =>
    request<{ redirect_to: string }>(
      `/auth/github/installations/pending/${encodeURIComponent(token)}`,
      {
        method: "POST",
        body: JSON.stringify({ installation_id: installationId }),
      }
    ),


  linkedIdentities: () => request<LinkedIdentities>("/account/identities"),

  signInEmails: () => request<SignInEmails>("/account/emails"),

  /** Mails a confirmation link to the NEW address; nothing changes until it is used. */
  requestEmailChange: (email: string) =>
    request<{ status: "sent"; message: string; dev_link: string | null }>("/account/email", {
      method: "POST",
      body: JSON.stringify({ email }),
    }),

  removePriorEmail: (email: string) =>
    request<{ removed: string }>(`/account/emails/${encodeURIComponent(email)}`, {
      method: "DELETE",
    }),

  /** A full-page navigation, not a fetch: it ends on GitHub's consent screen. */
  githubLinkUrl: () => `${API_BASE_URL}/account/identities/github/link`,

  unlinkIdentity: (identityId: string) =>
    request<{ ok: boolean }>(`/account/identities/${encodeURIComponent(identityId)}`, {
      method: "DELETE",
    }),

  personalMemory: () => request<PersonalMemory>("/account/memory"),

  setName: (name: string) =>
    request<{ name: string }>("/account/name", {
      method: "PUT",
      body: JSON.stringify({ name }),
    }),

  setMemoryEnabled: (enabled: boolean) =>
    request<{ enabled: boolean }>("/account/memory/settings", {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    }),

  setOrgMemoryEnabled: (enabled: boolean) =>
    request<{ org_enabled: boolean }>("/account/memory/org", {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    }),

  pinMemory: (id: string, pinned: boolean) =>
    request<{ id: string; pinned: boolean }>(`/account/memory/${encodeURIComponent(id)}/pin`, {
      method: "POST",
      body: JSON.stringify({ pinned }),
    }),

  forgetMemory: (id: string) =>
    request<{ deleted: string }>(`/account/memory/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),

  clearMemory: () => request<{ deleted: number }>("/account/memory", { method: "DELETE" }),

  getOwnModel: () =>
    request<{ model: OwnModel | null; presets: ModelPreset[] }>("/account/llm-model"),
  /** Saves every model the key lists. `type_ids` (nothing saved): the provider has no list. */
  saveOwnModel: (preset: string, apiKey: string, limits: OwnLimits, models: string[] = []) =>
    request<{ model: OwnModel | null; type_ids?: string }>("/account/llm-model", {
      method: "PUT",
      body: JSON.stringify({ preset, models, api_key: apiKey, ...limits }),
    }),
  setOwnModelUse: (useEverywhere: boolean) =>
    request<{ model: OwnModel }>("/account/llm-model/use", {
      method: "PUT",
      body: JSON.stringify({ use_everywhere: useEverywhere }),
    }),
  saveOwnLimits: (limits: OwnLimits) =>
    request<{ model: OwnModel }>("/account/llm-model/limits", {
      method: "PUT",
      body: JSON.stringify(limits),
    }),
  deleteOwnModel: () => request<void>("/account/llm-model", { method: "DELETE" }),

  /** Company-wide topics (admin), or one space's (its owner). */
};
