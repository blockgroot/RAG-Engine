import { useEffect, useState } from "react";
import {
  api,
  ApiError,
  ConnectionRecord,
  JobRecord,
  SharingWarning,
  SyncChanges,
} from "@/lib/api/index";
import { syncPagesDetail, syncPercent, syncPhaseHeadline } from "@/lib/syncProgress";
import { formatReauthReason } from "@/lib/reauthReason";
import { DriveFolderPicker } from "./DriveFolderPicker";
import { LinearTeamPicker } from "./LinearTeamPicker";
import { SlackChannelPicker } from "./SlackChannelPicker";
import { SlackMemberInvitePicker } from "./SlackMemberInvitePicker";
import { JobStatusBadge } from "./JobStatusBadge";
import { BrandGlyph, type BrandName } from "../brand/BrandGlyph";

const PROVIDER_LABELS: Record<string, string> = {
  notion: "Notion",
  google: "Google Drive",
  github: "GitHub",
  slack: "Slack",
  linear: "Linear",
};

const BRAND_GLYPH: Record<string, BrandName> = {
  notion: "notion",
  google: "drive",
  github: "github",
  slack: "slack",
  linear: "linear",
};

const ACTIVE = new Set(["queued", "running"]);

function friendlyWhen(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const now = new Date();
  const sameDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  const time = d.toLocaleTimeString(undefined, {
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  });
  if (sameDay) return `today at ${time}`;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  const wasYesterday =
    d.getFullYear() === yesterday.getFullYear() &&
    d.getMonth() === yesterday.getMonth() &&
    d.getDate() === yesterday.getDate();
  if (wasYesterday) return `yesterday at ${time}`;
  const date = d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return `${date} at ${time}`;
}


function githubInstallSettingsUrl(installationId: string): string {
  return `https://github.com/settings/installations/${encodeURIComponent(installationId)}`;
}

function googleFolderUrl(folderId: string): string {
  return `https://drive.google.com/drive/folders/${encodeURIComponent(folderId)}`;
}

const NOTION_MANAGE_URL = "https://www.notion.so";

const LINEAR_MANAGE_URL = "https://linear.app/settings/integrations";

type Provider = "notion" | "google" | "github" | "slack" | "linear";

function manageExternalHref(
  provider: Provider,
  connection: ConnectionRecord
): string | null {
  if (provider === "github") {
    // GitHub's own link for the installation (organization or personal
    // account); the hand-built one below is only right for a personal one.
    const url = connection.source_config?.manage_url;
    if (url) return url;
    const id = connection.source_config?.installation_id;
    return id ? githubInstallSettingsUrl(id) : null;
  }
  if (provider === "google") {
    const folderId = connection.source_config?.folder_id;
    return folderId
      ? googleFolderUrl(folderId)
      : "https://drive.google.com/drive/my-drive";
  }
  if (provider === "notion") {
    return NOTION_MANAGE_URL;
  }
  if (provider === "linear") {
    return LINEAR_MANAGE_URL;
  }
  return null;
}

/** Who may get answers from this source -- said on the card because the
 * guarantee differs per source, and a half-enforced one that reads as whole
 * is worse than none (CLAUDE.md §3, document-level access). */
const ACCESS_NOTE: Record<Provider, string> = {
  google: "Each file answers only the people it's shared with in Drive.",
  slack: "Private channels answer only their members.",
  linear: "A private team's issues answer only that team and workspace admins.",
  github: "Private repos answer only people whose linked GitHub account can open them.",
  notion: "Everyone here can get answers from every shared page: Notion doesn't say who else can see a page.",
};

/** GitHub's install page opens only for the account the App is installed on
 * (a 404 for anyone else), so the button names that account. */
function manageExternalLabel(_provider: Provider, _connection: ConnectionRecord): string {
  return "Manage"; // a GitHub login is on the row and in the title
}

function manageExternalTitle(provider: Provider, connection: ConnectionRecord): string {
  if (provider === "github") {
    const login = connection.source_config?.account_login;
    return login
      ? `Open GitHub to add or remove repositories. Sign in to GitHub as ${login} first, or GitHub shows "page not found".`
      : "Open GitHub to add or remove repositories for this install";
  }
  if (provider === "google") {
    return "Open the linked Drive folder to add or remove files inside it";
  }
  if (provider === "linear") {
    return "Open Linear to review or revoke this integration's access";
  }
  return "Open Notion to share or unshare pages with this integration";
}

/** "last checked 12 minutes ago". `last_sync_at` is stamped on every ATTEMPT,
 * so this says the sync is alive, not that anything was ingested. */
function checkedAgo(iso: string): string {
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (!Number.isFinite(minutes) || minutes < 0) return "just now";
  if (minutes < 2) return "just now";
  if (minutes < 60) return `${minutes} minutes ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  const days = Math.round(hours / 24);
  return `${days} day${days === 1 ? "" : "s"} ago`;
}

export function ConnectionCard({
  provider,
  connection,
  lastJob,
  changes,
  checkingChanges,
  onUpdate,
  onConfigSaved,
  onDisconnected,
  needsReauth = false,
  onNeedsReauth,
  workspaceId,
  onMembersInvited,
  setupFirst = false,
}: {
  provider: Provider;
  connection: ConnectionRecord | undefined;
  lastJob?: JobRecord;
  changes?: SyncChanges | null;
  checkingChanges?: boolean;
  onUpdate: (connectionId: string) => void;
  onConfigSaved?: (connection: ConnectionRecord) => void;
  onDisconnected?: (connectionId: string) => void;
  needsReauth?: boolean;
  onNeedsReauth?: (needed: boolean) => void;
  workspaceId?: string;
  onMembersInvited?: () => void;
  /** The company's own app for this provider is not set up yet (OwnAppSetup). */
  setupFirst?: boolean;
}) {
  const available =
    provider === "notion" ||
    provider === "google" ||
    provider === "github" ||
    provider === "slack" ||
    provider === "linear";
  const isLive = provider === "github";
  const syncInProgress = !isLive && lastJob != null && ACTIVE.has(lastJob.status);
  const needsUpdate = !isLive && Boolean(changes?.has_changes);
  const folderConfigured = Boolean(connection?.source_config?.folder_id);
  const driveFolders = connection?.source_config?.folders
    ?? (connection?.source_config?.folder_id
      ? [{ id: connection.source_config.folder_id, name: connection.source_config.folder_name || "Drive folder" }]
      : []);
  const needsFolder = provider === "google" && connection && !folderConfigured;
  const channelIds = connection?.source_config?.channel_ids ?? [];
  const channelsConfigured = channelIds.length > 0;
  const needsChannels = provider === "slack" && connection && !channelsConfigured;
  const teamIds = connection?.source_config?.team_ids ?? [];
  const teamsConfigured = teamIds.length > 0;
  const needsTeams = provider === "linear" && connection && !teamsConfigured;
  const [changingFolder, setChangingFolder] = useState(false);
  const [changingChannels, setChangingChannels] = useState(false);
  const [changingTeams, setChangingTeams] = useState(false);
  const [invitingMembers, setInvitingMembers] = useState(false);
  const [folderHint, setFolderHint] = useState<string | null>(null);
  const [removingFolder, setRemovingFolder] = useState<string | null>(null);
  // Files Google will not report sharing for, so not indexed. On the card:
  // the picker closes on save.
  const [sharing, setSharing] = useState<SharingWarning | null>(null);
  const [disconnecting, setDisconnecting] = useState(false);
  const [disconnectError, setDisconnectError] = useState<string | null>(null);

  const repoSelection = connection?.source_config?.repository_selection;
  const repos = connection?.source_config?.repos ?? [];
  const manageHref = connection ? manageExternalHref(provider, connection) : null;
  const [refreshingScope, setRefreshingScope] = useState(false);
  const [scopeError, setScopeError] = useState<string | null>(null);
  const [githubListFresh, setGithubListFresh] = useState(false);

  async function refreshScope() {
    if (!connection) return;
    setRefreshingScope(true);
    setScopeError(null);
    try {
      const scope = workspaceId
        ? await api.refreshWorkspaceConnectionScope(workspaceId, connection.id)
        : await api.refreshConnectionScope(connection.id);
      onConfigSaved?.({
        ...connection,
        source_config: {
          ...connection.source_config,
          repository_selection: scope.repository_selection,
          repos: scope.repos,
        },
      });
      setGithubListFresh(true);
    } catch (err) {
      setGithubListFresh(false);
      noteReauth(err);
      setScopeError(err instanceof Error ? err.message : "Could not refresh repositories.");
    } finally {
      setRefreshingScope(false);
    }
  }

  const [configError, setConfigError] = useState<string | null>(null);

  useEffect(() => {
    if (syncInProgress) setFolderHint(null);
  }, [syncInProgress]);

  const docsCheckedFresh =
    !isLive &&
    Boolean(connection) &&
    !needsFolder &&
    !needsChannels &&
    !needsTeams &&
    !syncInProgress &&
    !checkingChanges &&
    !needsUpdate &&
    changes != null &&
    !changes.has_changes;

  const showDocsJobBadge =
    !isLive && Boolean(lastJob) && !needsUpdate && !checkingChanges;
  const showGithubUpToDate =
    isLive && Boolean(connection) && githubListFresh && !refreshingScope && !scopeError;

  /** Stop syncing one folder: its files are removed now, the others re-synced. */
  async function removeFolder(id: string) {
    if (!connection) return;
    const keep = driveFolders.map((f) => f.id).filter((x) => x !== id);
    setRemovingFolder(id);
    setConfigError(null);
    try {
      const result = workspaceId
        ? await api.setWorkspaceConnectionConfig(workspaceId, connection.id, keep)
        : await api.setConnectionConfig(connection.id, keep);
      setFolderHint("Folder removed. Its files leave Handbook in the sync now running; the other folders stay indexed.");
      onConfigSaved?.({ ...connection, source_config: result.config });
    } catch (err) {
      setConfigError(err instanceof Error ? err.message : "Could not remove that folder.");
    } finally {
      setRemovingFolder(null);
    }
  }

  async function handleDisconnect() {
    if (!connection || disconnecting) return;
    const label = PROVIDER_LABELS[provider];
    const ok = window.confirm(
      isLive
        ? `Disconnect ${label}? Live answers for this scope will stop until you connect again.`
        : `Disconnect ${label}? Indexed documents for this source will be deleted and answers will stop using them.`
    );
    if (!ok) return;
    setDisconnecting(true);
    setDisconnectError(null);
    try {
      if (workspaceId) {
        await api.disconnectWorkspaceConnection(workspaceId, connection.id);
      } else {
        await api.disconnectConnection(connection.id);
      }
      onDisconnected?.(connection.id);
    } catch (err) {
      setDisconnectError(err instanceof Error ? err.message : "Could not disconnect.");
    } finally {
      setDisconnecting(false);
    }
  }

  function noteReauth(err: unknown) {
    if (err instanceof ApiError && err.code === "oauth_reauth_required") {
      onNeedsReauth?.(true);
      return true;
    }
    return false;
  }

  const statusLine = (() => {
        // Last sync, the automatic check and "up to date" were three lines that
        // said one thing; now they are one.
        if (!connection || needsReauth || needsFolder || needsChannels || needsTeams || syncInProgress) return null;
        const synced =
          showDocsJobBadge && lastJob?.status === "succeeded"
            ? `Synced ${friendlyWhen(lastJob.finished_at || lastJob.created_at)}`
            : null;
        const pages =
          synced && lastJob?.doc_count ? `${lastJob.doc_count} page${lastJob.doc_count === 1 ? "" : "s"}` : null;
        const parts = [
          synced ?? (isLive ? "Read live" : "Syncs automatically"),
          pages,
          !needsUpdate &&
            (connection.last_sync_at
              ? `checked ${checkedAgo(connection.last_sync_at)}`
              : "first check within the hour"),
          (docsCheckedFresh || showGithubUpToDate) && "up to date",
        ].filter(Boolean);
        return (
          <p className="source-row-foot">
            <span className="source-dot" aria-hidden />
            <span>
              {parts[0]}
              {parts.length > 1 && <small>{parts.slice(1).join(" · ")}</small>}
            </span>
          </p>
        );
  })();

  return (
    <div className={`card source-row source-row--${provider}${connection ? " is-linked" : ""}`}>
      <div className="source-row-head">
        <div className="source-row-main">
          <span className="source-row-mark">
            <BrandGlyph name={BRAND_GLYPH[provider]} size={28} />
          </span>
          <div className="source-row-copy">
            <h3>{PROVIDER_LABELS[provider]}</h3>
            <p className="source-row-kind">
              {provider === "github"
                ? workspaceId
                  ? "This space only"
                  : "Company-wide Code tab"
                : isLive
                  ? "Live answers"
                  : "Synced documents"}
              {connection && (
                <>
                  {" · "}
                  {connection.external_workspace_name || "Connected"}
                  {provider === "google" && folderConfigured
                    ? ` · ${driveFolders.length > 1 ? `${driveFolders.length} folders` : driveFolders[0]?.name}`
                    : ""}
                  {provider === "slack" && channelsConfigured
                    ? ` · ${channelIds.length} channel${channelIds.length === 1 ? "" : "s"}`
                    : ""}
                  {provider === "linear" && teamsConfigured
                    ? ` · ${teamIds.length} team${teamIds.length === 1 ? "" : "s"}`
                    : ""}
                </>
              )}
              {isLive && connection && repoSelection !== "all" && repos.length > 0
                ? ` · ${repos.length} repo${repos.length === 1 ? "" : "s"}`
                : ""}
            </p>
            {connection && (
              <p className="source-access">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" aria-hidden>
                  <rect x="5" y="11" width="14" height="9" rx="2" stroke="currentColor" strokeWidth="2" />
                  <path d="M8 11V8a4 4 0 0 1 8 0v3" stroke="currentColor" strokeWidth="2" />
                </svg>
                {ACCESS_NOTE[provider]}
              </p>
            )}
          </div>
        </div>

        {!available && <span className="badge">Coming soon</span>}
        {statusLine && <div className="source-row-status">{statusLine}</div>}

        <div className="source-row-actions">
          {available && !connection && setupFirst && (
            <span className="muted">
              {workspaceId
                ? "A company admin sets up the company's app in Sources first"
                : "Set up your company's app above first"}
            </span>
          )}
          {available && !connection && !setupFirst && (
            <a
              className="button"
              href={workspaceId ? api.connectWorkspaceUrl(workspaceId, provider) : api.connectUrl(provider)}
            >
              {provider === "github"
                ? workspaceId
                  ? "Connect personal account"
                  : "Connect company account"
                : "Connect"}
            </a>
          )}
          {connection && manageHref && (
            <a
              className="button button-secondary"
              href={manageHref}
              target="_blank"
              rel="noreferrer"
              title={manageExternalTitle(provider, connection)}
            >
              {manageExternalLabel(provider, connection)}
            </a>
          )}
          {connection && !isLive && !needsFolder && !needsChannels && !needsTeams && needsUpdate && (
            <button
              className="button"
              type="button"
              onClick={() => onUpdate(connection.id)}
              disabled={syncInProgress}
            >
              {syncInProgress ? "Updating…" : "Update"}
            </button>
          )}
          {connection && needsReauth && !setupFirst && (
            <a
              className="button"
              href={workspaceId ? api.connectWorkspaceUrl(workspaceId, provider) : api.connectUrl(provider)}
            >
              Reconnect
            </a>
          )}
          {connection && (
            <details
              className="source-more"
              onClick={(e) => {
                if ((e.target as HTMLElement).closest(".source-more-item")) (e.currentTarget as HTMLDetailsElement).open = false;
              }}
              onToggle={(e) => {
                // One menu at a time: a click anywhere else closes it.
                const menu = e.currentTarget;
                if (!menu.open) return;
                const away = (ev: MouseEvent) => {
                  if (!menu.contains(ev.target as Node)) {
                    menu.open = false;
                    document.removeEventListener("mousedown", away);
                  }
                };
                document.addEventListener("mousedown", away);
              }}
            >
              <summary aria-label="More actions" title="More actions">⋯</summary>
              <div className="source-more-menu">
          {provider === "google" &&
            connection &&
            folderConfigured &&
            !changingFolder &&
            !syncInProgress && (
              <button
                className="source-more-item"
                type="button"
                onClick={() => {
                  setChangingFolder(true);
                  setFolderHint(null);
                  setConfigError(null);
                }}
                title="Add or remove the Drive folders this connection syncs"
              >
                Folders
              </button>
            )}
          {provider === "linear" &&
            connection &&
            teamsConfigured &&
            !changingTeams &&
            !syncInProgress && (
              <button
                className="source-more-item"
                type="button"
                onClick={() => {
                  setChangingTeams(true);
                  setFolderHint(null);
                  setConfigError(null);
                }}
                title="Add or remove the Linear teams this connection reads"
              >
                Change teams
              </button>
            )}
          {provider === "slack" &&
            connection &&
            channelsConfigured &&
            !changingChannels &&
            !syncInProgress && (
              <button
                className="source-more-item"
                type="button"
                onClick={() => {
                  setChangingChannels(true);
                  setFolderHint(null);
                  setConfigError(null);
                }}
                title="Add or remove connected Slack channels"
              >
                Change channels
              </button>
            )}
          {provider === "slack" &&
            workspaceId &&
            connection &&
            channelsConfigured &&
            !changingChannels &&
            !syncInProgress && (
              <button
                className="source-more-item"
                type="button"
                onClick={() => {
                  setInvitingMembers((v) => !v);
                  setConfigError(null);
                }}
                title="Invite members of your connected Slack channel(s) to this space"
              >
                {invitingMembers ? "Hide invite" : "Invite members"}
              </button>
            )}
          {connection && isLive && (
            <button
              className="source-more-item"
              type="button"
              onClick={refreshScope}
              disabled={refreshingScope}
              title="Add or remove repos on GitHub (Manage), then pull the new list here"
            >
              {refreshingScope ? "Refreshing…" : "Refresh list"}
            </button>
          )}
          {!syncInProgress && (
            <button
              className="source-more-item is-danger"
              type="button"
              onClick={handleDisconnect}
              disabled={disconnecting}
              title="Remove this connection and its indexed documents"
            >
              {disconnecting ? "Disconnecting…" : "Disconnect"}
            </button>
          )}
              </div>
            </details>
          )}
        </div>
      </div>

      {isLive && connection && (scopeError || (repoSelection !== "all" && repos.length === 0)) && (
        <div className="stack source-live-copy" style={{ marginTop: "0.75rem", gap: "0.4rem" }}>
          {repoSelection !== "all" && repos.length === 0 && (
            <p className="muted" style={{ margin: 0 }}>
              No repos linked yet — manage access on GitHub, then refresh the list.
            </p>
          )}
          {scopeError && <div className="banner banner-warn">{scopeError}</div>}
        </div>
      )}

      {needsFolder && connection && (
        <div className="stack" style={{ marginTop: "0.9rem" }}>
          <DriveFolderPicker
            connectionId={connection.id}
            workspaceId={workspaceId}
            inputId={`folder-${provider}`}
            onSaved={(config, meta) => {
              setConfigError(null);
              setFolderHint(null);
              setSharing(meta?.sharing ?? null);
              onConfigSaved?.({ ...connection, source_config: config });
            }}
            onError={(message) => setConfigError(message || null)}
          />
          {configError && <div className="banner banner-warn">{configError}</div>}
        </div>
      )}


      {provider === "google" && connection && folderConfigured && changingFolder && (
        <div className="stack" style={{ marginTop: "0.9rem" }}>
          <ul className="stack" style={{ margin: 0, padding: 0, listStyle: "none", gap: "0.15rem" }}>
            {driveFolders.map((f) => (
              <li key={f.id} style={{ display: "flex", gap: "0.6rem", alignItems: "center", justifyContent: "space-between" }}>
                <span>{f.name}</span>
                {driveFolders.length > 1 && (
                  <button
                    type="button"
                    className="button button-ghost button-sm"
                    disabled={removingFolder !== null}
                    onClick={() => removeFolder(f.id)}
                    aria-label={`Stop syncing ${f.name}`}
                  >
                    {removingFolder === f.id ? "Removing…" : "Remove"}
                  </button>
                )}
              </li>
            ))}
          </ul>
          <DriveFolderPicker
            connectionId={connection.id}
            workspaceId={workspaceId}
            inputId={`folder-add-${provider}`}
            mode="add"
            currentFolderIds={driveFolders.map((f) => f.id)}
            onSaved={(config, meta) => {
              setConfigError(null);
              setSharing(meta?.sharing ?? null);
              setFolderHint("Folder added. Indexing it has been queued.");
              onConfigSaved?.({ ...connection, source_config: config });
            }}
            onError={(message) => setConfigError(message || null)}
            onCancel={() => {
              setChangingFolder(false);
              setConfigError(null);
            }}
          />
          {folderHint && <p className="muted" style={{ margin: 0 }}>{folderHint}</p>}
          {configError && <div className="banner banner-warn">{configError}</div>}
        </div>
      )}

      {/* A fresh Slack connection has no channels, and the other pickers need
          `channelsConfigured`: without this the card reads "Linked" yet indexes nothing. */}
      {needsChannels && connection && (
        <div className="stack" style={{ marginTop: "0.9rem" }}>
          <p className="muted" style={{ margin: 0 }}>
            Pick the channels Handbook may read. Nothing is indexed until you choose.
          </p>
          <SlackChannelPicker
            connectionId={connection.id}
            workspaceId={workspaceId}
            currentChannelIds={channelIds}
            onSaved={(config) => {
              setConfigError(null);
              setFolderHint("Channels saved. Indexing has been queued.");
              onNeedsReauth?.(false);
              onConfigSaved?.({ ...connection, source_config: config });
            }}
            onError={(message) => setConfigError(message || null)}
          />
          {configError && <div className="banner banner-warn">{configError}</div>}
        </div>
      )}

      {/* Linear's sign-in grants every team the account can see, so, like
          Slack's channels, the teams are picked here before anything syncs. */}
      {connection && (needsTeams || (provider === "linear" && changingTeams)) && (
        <div className="stack" style={{ marginTop: "0.9rem" }}>
          {needsTeams && (
            <p className="muted" style={{ margin: 0 }}>
              Pick the teams Handbook may read. Nothing is indexed until you choose.
            </p>
          )}
          <LinearTeamPicker
            connectionId={connection.id}
            workspaceId={workspaceId}
            currentTeamIds={teamIds}
            onSaved={(config, meta) => {
              setConfigError(null);
              setChangingTeams(false);
              onNeedsReauth?.(false);
              const purged = meta?.documents_purged ?? 0;
              setFolderHint(
                meta?.teams_changed && purged === 0
                  ? "Teams updated. Issues from removed teams leave Handbook in the sync now running; the rest stay indexed."
                  : "Teams saved. Indexing has been queued."
              );
              onConfigSaved?.({ ...connection, source_config: config });
            }}
            onError={(message) => setConfigError(message || null)}
            onCancel={
              needsTeams
                ? undefined
                : () => {
                    setChangingTeams(false);
                    setConfigError(null);
                  }
            }
          />
          {configError && <div className="banner banner-warn">{configError}</div>}
        </div>
      )}

      {provider === "slack" && connection && channelsConfigured && changingChannels && (
        <div className="stack" style={{ marginTop: "0.9rem" }}>
          <SlackChannelPicker
            connectionId={connection.id}
            workspaceId={workspaceId}
            currentChannelIds={channelIds}
            onSaved={(config, meta) => {
              setConfigError(null);
              setChangingChannels(false);
              onNeedsReauth?.(false);
              const purged = meta?.documents_purged ?? 0;
              setFolderHint(
                meta?.channels_changed
                  ? purged > 0
                    ? `Channels updated · ${purged} thread${purged === 1 ? "" : "s"} from removed channels taken out. Run Update to index the new selection.`
                    : "Channels updated. Run Update to index the new selection."
                  : "Channels saved."
              );
              onConfigSaved?.({ ...connection, source_config: config });
            }}
            onError={(message) => setConfigError(message || null)}
            onCancel={() => {
              setChangingChannels(false);
              setConfigError(null);
            }}
          />
          {configError && <div className="banner banner-warn">{configError}</div>}
        </div>
      )}

      {provider === "slack" &&
        workspaceId &&
        connection &&
        channelsConfigured &&
        !changingChannels &&
        invitingMembers && (
          <div className="stack" style={{ marginTop: "0.9rem" }}>
            <SlackMemberInvitePicker
              workspaceId={workspaceId}
              connectionId={connection.id}
              channelIds={channelIds}
              channelNames={connection.source_config?.channel_names}
              onInvited={onMembersInvited}
            />
          </div>
        )}


      {folderHint && !changingFolder && !changingChannels && (
        <p className="muted" style={{ marginTop: "0.65rem" }}>
          {folderHint}
        </p>
      )}

      {lastJob && !needsReauth && (syncInProgress || (showDocsJobBadge && lastJob.status === "failed")) && (
        <div className="stack" style={{ marginTop: "0.55rem", gap: "0.35rem" }}>
          <p
            className="muted"
            style={{ margin: 0, display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}
          >
            <JobStatusBadge status={lastJob.status} />
            {ACTIVE.has(lastJob.status) ? syncPhaseHeadline(lastJob) : "Update failed — try again"}
          </p>
          {ACTIVE.has(lastJob.status) && (
            <>
              <p className="muted" style={{ margin: 0, fontSize: "0.85rem" }}>
                {syncPagesDetail(lastJob, provider)}
              </p>
              {syncPercent(lastJob) != null && (
                <div
                  className="sync-progress"
                  role="progressbar"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={syncPercent(lastJob) ?? 0}
                >
                  <div
                    className="sync-progress-bar"
                    style={{ width: `${syncPercent(lastJob)}%` }}
                  />
                </div>
              )}
            </>
          )}
        </div>
      )}


      {connection && !needsFolder && !needsChannels && !needsTeams && needsUpdate && !syncInProgress && (
        <p className="muted" style={{ marginTop: "0.65rem" }}>
          {[
            changes!.new_count > 0 ? `${changes!.new_count} new` : null,
            changes!.updated_count > 0 ? `${changes!.updated_count} edited` : null,
            changes!.removed_count > 0 ? `${changes!.removed_count} removed` : null,
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
      )}

      {connection && checkingChanges && !syncInProgress && !isLive && !needsFolder && !needsChannels && !needsTeams && (
        <p className="muted" style={{ marginTop: "0.65rem" }}>
          Checking…
        </p>
      )}

      {needsReauth && connection && (
        <div className="connection-reauth-box" role="alert">
          <span className="connection-reauth-ico" aria-hidden>
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none">
              <path
                d="M12 9v4m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </span>
          <div className="connection-reauth-body">
            <span className="connection-reauth-title">
              {setupFirst ? "Set up your company's app first" : "Access expired"}
            </span>
            <p className="connection-reauth-desc">
              {formatReauthReason(provider, connection.reauth_reason)}
            </p>
          </div>
        </div>
      )}
      {/* Shown to whoever saved the folder (admin or space owner) right after
          saving: unreadable sharing is theirs to fix, and they are looking now. */}
      {/* The same box from the last sync: sharing can change after the folder
          was picked. Hidden when the picker just said it. */}
      {!sharing &&
        lastJob?.status === "succeeded" &&
        (lastJob.permission_unreadable_documents ?? 0) > 0 && (
          <div className="connection-reauth-box" role="alert">
            <span className="connection-reauth-ico" aria-hidden>
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none">
                <path
                  d="M12 9v4m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </span>
            <div className="connection-reauth-body">
              <span className="connection-reauth-title">
                Handbook can’t see who{" "}
                {lastJob.permission_unreadable_documents}{" "}
                {provider === "slack"
                  ? lastJob.permission_unreadable_documents === 1
                    ? "thread is"
                    : "threads are"
                  : lastJob.permission_unreadable_documents === 1
                    ? "file is"
                    : "files are"}{" "}
                shared with
              </span>
              {/* Per provider: Drive indexes the file for the connected account only;
                  Slack leaves a channel with unreadable membership out entirely. */}
              <p className="connection-reauth-desc">
                {provider === "slack"
                  ? "Their threads were left out rather than shown to the wrong people. Check that Handbook is still a member of the private channel, reconnect Slack, then run Update."
                  : "New ones are added for the connected Google account only. Ones already indexed keep the sharing they last had, so someone removed from a file may still reach it until this is fixed. Make the connected account an owner or editor of the folder, then run Update."}
              </p>
            </div>
          </div>
        )}

      {sharing && (
        <div className="connection-reauth-box" role="alert">
          <span className="connection-reauth-ico" aria-hidden>
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none">
              <path
                d="M12 9v4m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </span>
          <div className="connection-reauth-body">
            <span className="connection-reauth-title">{sharing.title}</span>
            <p className="connection-reauth-desc">{sharing.detail}</p>
            {sharing.files.length > 0 && (
              // Named here: the picker can already open this folder in Drive.
              <p className="connection-reauth-desc">
                {sharing.files.join(", ")}
                {sharing.count > sharing.files.length
                  ? ` and ${sharing.count - sharing.files.length} more`
                  : ""}
              </p>
            )}
            <p className="connection-reauth-desc">{sharing.fix}</p>
          </div>
        </div>
      )}
      {disconnectError && (
        <div className="banner banner-warn" style={{ marginTop: "0.75rem" }} role="alert">
          {disconnectError}
        </div>
      )}
    </div>
  );
}
