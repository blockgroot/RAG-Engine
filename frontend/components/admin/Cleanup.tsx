"use client";

/**
 * Cleanup (code: organise), for whoever can fix a scope: company-wide copies for
 * an admin, a space's for its owner. The weekly run finds documents whose WORDS
 * match (not merely similar topics); here a person picks the copy to keep or
 * says they are not the same, which is never suggested again.
 *
 * Only groups the reviewer can open in full are listed; others are a count.
 * After "Keep", answers read the kept copy wherever both match
 * (`retrieval._prefer_kept`), and the group moves to "Kept". There, "Archive"
 * marks, renames and moves the Drive copies into an Archive folder beside them,
 * as the reviewer (their own Google sign-in); Restore undoes it. Nothing is
 * deleted. Notion copies are linked, for the reviewer to archive in Notion.
 *
 * Laid out like the other review pages (Colleague answers, gaps): a one-line
 * summary, then collapsed rows. What archiving does is said once, not per row.
 */

import { useEffect, useState } from "react";

import {
  ApiError, api, type ArchiveResult, type DecidedGroup, type DuplicateGroup, type OrganisePage,
} from "@/lib/api/index";

const TOOL: Record<string, string> = { google: "Google Drive", notion: "Notion" };

function when(iso: string | null) {
  return iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : null;
}

/** ``text`` with the words that differ from ``other`` marked: the same start
 * and end are plain, so "900" vs "400" is what the eye lands on. */
function Marked({ text, other }: { text: string; other: string }) {
  const a = text.split(" ");
  const b = other.split(" ");
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let end = 0;
  while (end < a.length - start && end < b.length - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++;
  return (
    <>
      {a.slice(0, start).join(" ")}{start ? " " : ""}
      <mark>{a.slice(start, a.length - end).join(" ")}</mark>
      {end ? " " : ""}{a.slice(a.length - end).join(" ")}
    </>
  );
}

function tools(docs: { provider: string }[]) {
  return [...new Set(docs.map((d) => TOOL[d.provider] ?? d.provider))].join(", ");
}

export function Cleanup({ workspaceId }: { workspaceId?: string | null }) {
  const [page, setPage] = useState<OrganisePage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [results, setResults] = useState<Record<string, ArchiveResult[]>>({});

  useEffect(() => {
    api.organise(workspaceId).then(setPage).catch(() => setError("Could not load this page."));
    // Back from Google's sign-in.
    if (new URLSearchParams(window.location.search).get("link_error") === "google") {
      setError("Google sign-in didn't work. Use your own work Google account and allow Drive access.");
    }
  }, [workspaceId]);

  async function run(key: string, work: () => Promise<unknown>, failed: string) {
    setBusy(key);
    setError(null);
    try {
      await work();
      setPage(await api.organise(workspaceId));
    } catch (err) {
      setError(
        err instanceof ApiError && err.message === "google_not_connected"
          ? "Connect your Google account first."
          : err instanceof ApiError ? err.message : failed,
      );
    } finally {
      setBusy(null);
    }
  }

  if (!page) {
    return error ? <p className="act-card-error" role="alert">{error}</p> : <p className="muted">Loading…</p>;
  }

  const blockedByCompany = !!workspaceId && !page.company_enabled;
  const connectUrl = api.organiseGoogleConnectUrl(workspaceId);
  const needsArchive = page.decided.some((g) => g.documents.slice(1).some((d) => d.provider === "google" && !d.archived_at));

  return (
    <>
      <div className="cleanup-bar">
        <p className="hero-facts">
          {page.enabled ? (
            <>
              <b>{page.groups.length}</b> to review<span aria-hidden>·</span>
              <b>{page.decided.length}</b> kept<span aria-hidden>·</span>checked weekly
            </>
          ) : blockedByCompany ? (
            "Your company's admin has turned Cleanup off."
          ) : (
            "Off. Turn on to check Google Drive and Notion once a week."
          )}
        </p>
        <label className="cleanup-switch">
          <span>Weekly check</span>
          <span className="agent-switch">
            <input
              type="checkbox"
              role="switch"
              checked={page.enabled}
              disabled={busy === "switch" || blockedByCompany}
              onChange={(e) => run("switch", () => api.setOrganise(e.target.checked, workspaceId), "Could not change this.")}
            />
            <span aria-hidden />
          </span>
        </label>
      </div>

      {error && <p className="act-card-error" role="alert">{error}</p>}

      {page.enabled && (
        <section className="room-section gap-section" aria-label="To review">
          {page.groups.length === 0 ? (
            <div className="gap-clear">
              <span className="gap-clear-mark" aria-hidden>
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
                  <path d="m5 12.5 4.5 4.5L19 7.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </span>
              <div>
                <b>{page.hidden ? "Nothing here you can review" : "Nothing to clean up"}</b>
                <p className="muted">Handbook checks again within a week.</p>
              </div>
            </div>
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
                  onKeep={(id) => run(g.id, () => api.keepDuplicate(g.documents.map((d) => d.id), id, workspaceId), "Could not save that.")}
                  onDismiss={() => run(g.id, () => api.dismissDuplicates(g.documents.map((d) => d.id), workspaceId), "Could not save that.")}
                />
              ))}
            </ul>
          )}
          {(page.hidden > 0 || page.more) && (
            <p className="muted cleanup-note">
              {page.hidden > 0 &&
                `${page.hidden} more hold${page.hidden === 1 ? "s" : ""} documents you can't open, so ${page.hidden === 1 ? "it isn't" : "they aren't"} shown. `}
              {page.more && "More appear once you've gone through these."}
            </p>
          )}
        </section>
      )}

      {page.decided.length > 0 && (
        <section className="room-section gap-section" aria-labelledby="cleanup-kept">
          <h2 id="cleanup-kept" className="gap-label">Kept in the last 30 days</h2>
          {needsArchive && (
            <p className="gap-hint is-weak cleanup-archive-note">
              <span>
                Archive renames the other Drive copies &ldquo;Old –&rdquo; and moves them into an Archive folder beside
                them, as you. Nothing is deleted; Restore undoes it.
              </span>
              {!page.google_connected && (
                <a href={connectUrl} className="button button-sm">Connect Google</a>
              )}
            </p>
          )}
          <ul className="gap-list">
            {page.decided.map((g, i) => (
              <DecidedItem
                key={g.id}
                group={g}
                index={i}
                busy={busy === g.id}
                canArchive={page.google_connected}
                results={results[g.id]}
                onArchive={() =>
                  run(g.id, async () => {
                    const { results: done } = await api.archiveCopies(g.documents.map((d) => d.id), workspaceId);
                    setResults((r) => ({ ...r, [g.id]: done }));
                  }, "Could not archive them.")
                }
                onRestore={(id) => run(g.id, () => api.restoreCopy(id, workspaceId), "Could not restore it.")}
              />
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

function OpenLink({ uri, title }: { uri: string | null; title: string }) {
  if (!uri) return null;
  return (
    <a href={uri} target="_blank" rel="noreferrer" className="cleanup-open" aria-label={`Open ${title}`}>
      Open
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" aria-hidden>
        <path d="M14 5h5v5M19 5l-8 8M17 14v5H5V7h5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </a>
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
  const contained = group.pairs.some((p) => p.verdict === "contained");

  return (
    <li className={`gap-item${changed.length ? " is-alerting" : ""}`} style={{ ["--i" as string]: index }}>
      <details>
        <summary>
          <span className="gap-count" aria-hidden>
            <b>{group.documents.length}</b>
            <small>copies</small>
          </span>
          <span className="gap-head">
            <span className="gap-item-question">{group.documents[0].title}</span>
            <span className="gap-item-meta muted">
              {tools(group.documents)}
              {contained ? " · one is part of another" : ""}
            </span>
          </span>
          {changed.length > 0 && <span className="gap-flag">They differ</span>}
          <span className="gap-chevron" aria-hidden>›</span>
        </summary>

        <div className="gap-body">
          {changed.length > 0 && (
            <div className="gap-hint is-missing">
              Check which is right before you keep one:
              <ul className="cleanup-changes">
                {changed.map((c, i) => (
                  <li key={i}>
                    <span><small>{c.a}</small><Marked text={c.x} other={c.y} /></span>
                    <span><small>{c.b}</small><Marked text={c.y} other={c.x} /></span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <fieldset className="cleanup-docs" disabled={busy}>
            <legend className="gap-label">Keep</legend>
            {group.documents.map((d) => {
              const edited = when(d.last_modified);
              return (
                <label key={d.id} className="cleanup-doc">
                  <input type="radio" name={`keep-${group.id}`} checked={selected === d.id} onChange={() => onSelect(d.id)} />
                  <span>
                    <b>{d.title}</b>
                    <small className="muted">
                      {TOOL[d.provider] ?? d.provider}
                      {edited ? ` · edited ${edited}` : ""}
                      {d.last_editor ? ` by ${d.last_editor}` : ""}
                    </small>
                  </span>
                  <OpenLink uri={d.uri} title={d.title} />
                </label>
              );
            })}
          </fieldset>

          <div className="gap-actions">
            <button type="button" className="button button-sm" disabled={busy} onClick={() => onKeep(selected)}>
              {busy ? "Saving…" : "Keep selected"}
            </button>
            <button type="button" className="button button-secondary button-sm" disabled={busy} onClick={onDismiss}>
              Not the same
            </button>
          </div>
        </div>
      </details>
    </li>
  );
}

function DecidedItem({
  group, index, busy, canArchive, results, onArchive, onRestore,
}: {
  group: DecidedGroup;
  index: number;
  busy: boolean;
  canArchive: boolean;
  results?: ArchiveResult[];
  onArchive: () => void;
  onRestore: (id: string) => void;
}) {
  const [kept, ...others] = group.documents;
  const toArchive = others.filter((d) => d.provider === "google" && !d.archived_at);
  const failed = (results ?? []).filter((r) => r.status !== "archived" && r.reason);
  const archived = others.filter((d) => d.archived_at).length;
  const status = archived === others.length ? "archived" : archived ? `${archived} of ${others.length} archived` : null;

  return (
    <li className="gap-item" style={{ ["--i" as string]: index }}>
      <details>
        <summary>
          <span className="gap-head">
            <span className="gap-item-question">{kept.title}</span>
            <span className="gap-item-meta muted">
              Kept · {others.length} other cop{others.length === 1 ? "y" : "ies"}
              {status ? ` · ${status}` : ""}
            </span>
          </span>
          <span className="gap-chevron" aria-hidden>›</span>
        </summary>

        <div className="gap-body cleanup-kept-body">
          <ul className="cleanup-docs">
            {others.map((d) => {
              const at = when(d.archived_at);
              return (
                <li key={d.id} className="cleanup-doc">
                  <span>
                    <b>{d.title}</b>
                    <small className="muted">
                      {TOOL[d.provider] ?? d.provider}
                      {at ? ` · archived ${at}` : d.provider === "google" ? "" : " · archive it in Notion yourself"}
                    </small>
                  </span>
                  <OpenLink uri={d.uri} title={d.title} />
                  {d.archived_at && (
                    <button type="button" className="button button-secondary button-sm" disabled={busy} onClick={() => onRestore(d.id)}>
                      Restore
                    </button>
                  )}
                </li>
              );
            })}
          </ul>

          {failed.length > 0 && (
            <ul className="gap-hint is-missing cleanup-failed">
              {failed.map((r) => (
                <li key={r.id}><b>{r.title}</b>: {r.reason}</li>
              ))}
            </ul>
          )}

          {toArchive.length > 0 && canArchive && (
            <div className="gap-actions">
              <button type="button" className="button button-sm" disabled={busy} onClick={onArchive}>
                {busy ? "Archiving…" : `Archive ${toArchive.length === 1 ? "the other copy" : `${toArchive.length} copies`}`}
              </button>
            </div>
          )}
        </div>
      </details>
    </li>
  );
}
