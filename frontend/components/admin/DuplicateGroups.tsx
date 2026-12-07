"use client";

/**
 * Organise duplicates, for whoever can fix a scope: company-wide copies for an
 * admin, a space's for its owner. The weekly run finds documents whose WORDS
 * match (not merely similar topics); here a person picks the copy to keep or
 * says they are not duplicates, which is never suggested again.
 *
 * Only groups the reviewer can open in full are listed; others are a count.
 * After "Keep", answers read the kept copy wherever both match
 * (`retrieval._prefer_kept`), and the group moves to "Decided". There,
 * "Archive the other copies" marks, renames and moves the Drive copies into an
 * Archive folder beside them, as the reviewer (their own Google sign-in);
 * Restore undoes it. Nothing is deleted. Notion copies are linked, for the
 * reviewer to archive in Notion.
 */

import { useEffect, useState } from "react";

import {
  ApiError, api, type ArchiveResult, type DecidedGroup, type DuplicateGroup, type OrganisePage,
} from "@/lib/api/index";

const TOOL: Record<string, string> = { google: "Google Drive", notion: "Notion" };

function when(iso: string | null) {
  return iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "unknown";
}

export function DuplicateGroups({ workspaceId }: { workspaceId?: string | null }) {
  const [page, setPage] = useState<OrganisePage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [results, setResults] = useState<Record<string, ArchiveResult[]>>({});

  useEffect(() => {
    api
      .organise(workspaceId)
      .then(setPage)
      .catch(() => setError("Could not load this page."));
    // Back from Google's sign-in.
    const params = new URLSearchParams(window.location.search);
    if (params.get("link_error") === "google") {
      setError("Google sign-in didn't work. Use your own work Google account and allow Drive access.");
    }
  }, [workspaceId]);

  const reload = async () => setPage(await api.organise(workspaceId));

  async function archiveGroup(group: DecidedGroup) {
    setBusy(group.id);
    setError(null);
    try {
      const { results: done } = await api.archiveCopies(group.documents.map((d) => d.id), workspaceId);
      setResults((r) => ({ ...r, [group.id]: done }));
      await reload();
    } catch (err) {
      setError(
        err instanceof ApiError && err.message === "google_not_connected"
          ? "Connect your Google account first."
          : err instanceof ApiError ? err.message : "Could not archive them.",
      );
    } finally {
      setBusy(null);
    }
  }

  async function restore(group: DecidedGroup, documentId: string) {
    setBusy(group.id);
    setError(null);
    try {
      await api.restoreCopy(documentId, workspaceId);
      await reload();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not restore it.");
    } finally {
      setBusy(null);
    }
  }

  async function toggle(enabled: boolean) {
    setBusy("switch");
    setError(null);
    try {
      await api.setOrganise(enabled, workspaceId);
      setPage(await api.organise(workspaceId));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not change this.");
    } finally {
      setBusy(null);
    }
  }

  async function decide(group: DuplicateGroup, keepId: string | null) {
    setBusy(group.id);
    setError(null);
    const ids = group.documents.map((d) => d.id);
    try {
      if (keepId) {
        await api.keepDuplicate(ids, keepId, workspaceId);
      } else {
        await api.dismissDuplicates(ids, workspaceId);
      }
      await reload();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save that.");
    } finally {
      setBusy(null);
    }
  }

  if (!page) {
    return error ? <p className="act-card-error" role="alert">{error}</p> : <p className="muted">Loading…</p>;
  }

  const blockedByCompany = !!workspaceId && !page.company_enabled;

  return (
    <>
      <section className="studio-panel agent-master" data-on={page.enabled} aria-labelledby="organise-switch">
        <div className="agent-master-head">
          <span className="agent-master-icon" aria-hidden>
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
              <path d="M8 5h11v12H8zM5 8v11h11" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" />
            </svg>
          </span>
          <div className="agent-master-copy">
            <h2 id="organise-switch">Finding duplicates is {page.enabled ? "on" : "off"}</h2>
            <p>
              {blockedByCompany
                ? "Your company's admin has not turned this on."
                : page.enabled
                  ? `Once a week Handbook looks for documents in ${workspaceId ? "this space" : "company-wide sources"} that are copies of each other, by their words, and lists them here.`
                  : "Turn it on to get a weekly list of copies of the same document in Google Drive and Notion."}
            </p>
          </div>
          <label className="agent-switch">
            <input
              type="checkbox"
              role="switch"
              checked={page.enabled}
              disabled={busy === "switch" || blockedByCompany}
              onChange={(e) => toggle(e.target.checked)}
              aria-label="Find duplicate documents"
            />
            <span aria-hidden />
          </label>
        </div>
      </section>

      {error && <p className="act-card-error" role="alert">{error}</p>}

      {page.enabled && (
        <section className="room-section gap-section" aria-label="Copies to review">
          {page.groups.length === 0 ? (
            <p className="muted">
              {page.hidden ? "Nothing here you can review." : "No copies found. The next check runs within a week."}
            </p>
          ) : (
            <ul className="gap-list">
              {page.groups.map((g, i) => (
                <GroupItem
                  key={g.id}
                  group={g}
                  index={i}
                  selected={choice[g.id] ?? g.documents[0].id}
                  onSelect={(id) => setChoice((c) => ({ ...c, [g.id]: id }))}
                  busy={busy === g.id}
                  onKeep={(id) => decide(g, id)}
                  onDismiss={() => decide(g, null)}
                />
              ))}
            </ul>
          )}
          {page.hidden > 0 && (
            <p className="muted">
              {page.hidden} more group{page.hidden === 1 ? " holds" : "s hold"} documents you can&rsquo;t open, so
              {page.hidden === 1 ? " it isn't" : " they aren't"} shown. The people who own those documents can sort them out.
            </p>
          )}
          {page.more && <p className="muted">More groups will show once you&rsquo;ve gone through these.</p>}
        </section>
      )}

      {page.decided.length > 0 && (
        <section className="room-section gap-section" aria-labelledby="organise-decided">
          <h2 id="organise-decided" className="gap-label">Decided in the last 30 days</h2>
          <ul className="gap-list">
            {page.decided.map((g) => (
              <DecidedItem
                key={g.id}
                group={g}
                busy={busy === g.id}
                googleConnected={page.google_connected}
                connectUrl={api.organiseGoogleConnectUrl(workspaceId)}
                results={results[g.id]}
                onArchive={() => archiveGroup(g)}
                onRestore={(id) => restore(g, id)}
              />
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

function GroupItem({
  group, index, selected, onSelect, busy, onKeep, onDismiss,
}: {
  group: DuplicateGroup;
  index: number;
  selected: string;
  onSelect: (id: string) => void;
  busy: boolean;
  onKeep: (id: string) => void;
  onDismiss: () => void;
}) {
  const title = (id: string) => group.documents.find((d) => d.id === id)?.title ?? "";
  const changed = group.pairs.flatMap((p) => p.changed.map(([a, b]) => ({ a: title(p.a), b: title(p.b), x: a, y: b })));
  const contained = group.pairs.find((p) => p.verdict === "contained");

  return (
    <li className="gap-item" style={{ ["--i" as string]: index }}>
      <details open={index === 0}>
        <summary>
          <span className="gap-count" aria-hidden>
            <b>{group.documents.length}</b>
            <small>copies</small>
          </span>
          <span className="gap-head">
            <span className="gap-item-question">{group.documents[0].title}</span>
            <span className="gap-item-meta muted">
              {group.documents.map((d) => TOOL[d.provider] ?? d.provider).filter((v, i, a) => a.indexOf(v) === i).join(", ")}
              {contained ? " · one is part of another" : ""}
            </span>
          </span>
          {changed.length > 0 && <span className="gap-flag">They differ</span>}
          <span className="gap-chevron" aria-hidden>›</span>
        </summary>

        <div className="gap-body">
          {changed.length > 0 && (
            <div className="gap-hint is-missing">
              These copies say different things. Check which is right before choosing:
              <ul className="dup-changes">
                {changed.map((c, i) => (
                  <li key={i}>
                    <span><small>{c.a}</small>{c.x}</span>
                    <span><small>{c.b}</small>{c.y}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <p className="gap-label">Which one should stay?</p>
          <fieldset className="dup-docs" disabled={busy}>
            <legend className="sr-only">Copy to keep</legend>
            {group.documents.map((d) => (
              <label key={d.id} className="dup-doc">
                <input type="radio" name={`keep-${group.id}`} checked={selected === d.id} onChange={() => onSelect(d.id)} />
                <span>
                  <b>{d.title}</b>
                  <small className="muted">
                    {TOOL[d.provider] ?? d.provider} · edited {when(d.last_modified)}
                    {d.last_editor ? ` by ${d.last_editor}` : ""}
                  </small>
                </span>
                {d.uri && (
                  <a href={d.uri} target="_blank" rel="noreferrer" className="button button-secondary button-sm">
                    Open
                  </a>
                )}
              </label>
            ))}
          </fieldset>

          <div className="dup-actions">
            <button type="button" className="button button-sm" disabled={busy} onClick={() => onKeep(selected)}>
              Keep this one
            </button>
            <button type="button" className="button button-secondary button-sm" disabled={busy} onClick={onDismiss}>
              Not duplicates
            </button>
          </div>
        </div>
      </details>
    </li>
  );
}

function DecidedItem({
  group, busy, googleConnected, connectUrl, results, onArchive, onRestore,
}: {
  group: DecidedGroup;
  busy: boolean;
  googleConnected: boolean;
  connectUrl: string;
  results?: ArchiveResult[];
  onArchive: () => void;
  onRestore: (id: string) => void;
}) {
  const [kept, ...others] = group.documents;
  const toArchive = others.filter((d) => d.provider === "google" && !d.archived_at);
  const notion = others.filter((d) => d.provider !== "google");
  const failed = (results ?? []).filter((r) => r.status !== "archived" && r.reason);

  return (
    <li className="gap-item dup-decided">
      <div className="gap-body dup-decided-body">
        <p>
          <b>Kept &ldquo;{kept.title}&rdquo;.</b> Handbook answers from it.
        </p>
        <ul className="dup-docs">
          {others.map((d) => (
            <li key={d.id} className="dup-doc">
              <span>
                <b>{d.title}</b>
                <small className="muted">
                  {TOOL[d.provider] ?? d.provider}
                  {d.archived_at
                    ? ` · archived ${when(d.archived_at)}`
                    : d.provider === "google" ? " · not archived" : " · archive it in Notion"}
                </small>
              </span>
              {d.uri && (
                <a href={d.uri} target="_blank" rel="noreferrer" className="button button-secondary button-sm">
                  Open
                </a>
              )}
              {d.archived_at && (
                <button type="button" className="button button-secondary button-sm" disabled={busy} onClick={() => onRestore(d.id)}>
                  Restore
                </button>
              )}
            </li>
          ))}
        </ul>

        {failed.length > 0 && (
          <ul className="gap-hint is-missing dup-failed">
            {failed.map((r) => (
              <li key={r.id}>
                <b>{r.title}</b>: {r.reason}
              </li>
            ))}
          </ul>
        )}

        {toArchive.length > 0 && (
          <div className="dup-actions">
            {googleConnected ? (
              <button type="button" className="button button-sm" disabled={busy} onClick={onArchive}>
                Archive the other {toArchive.length === 1 ? "copy" : `${toArchive.length} copies`}
              </button>
            ) : (
              <a href={connectUrl} className="button button-sm">
                Connect Google to archive
              </a>
            )}
            <small className="muted">
              Each copy is marked &ldquo;Replaced by&rdquo;, renamed &ldquo;Old –&rdquo; and moved into an Archive folder
              beside it, as you. Links keep working, nothing is deleted, and Restore undoes it.
            </small>
          </div>
        )}
        {notion.length > 0 && (
          <small className="muted">Handbook doesn&rsquo;t change Notion pages: archive {notion.length === 1 ? "that page" : "those pages"} in Notion.</small>
        )}
      </div>
    </li>
  );
}
