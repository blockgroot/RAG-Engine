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
 * Laid out like Shared answers: two tabs (to review, kept). A group's copies
 * sit side by side as choices, each with its own wording where they differ, so
 * comparing and picking are one step. What archiving does is said once.
 */

import { useEffect, useState } from "react";

import {
  ApiError, api, type ArchiveResult, type DecidedGroup, type DuplicateGroup, type OrganisePage,
} from "@/lib/api/index";

const TOOL: Record<string, string> = { google: "Google Drive", notion: "Notion" };
const LOGO: Record<string, string> = { google: "/brands/drive.png", notion: "/brands/notion.png" };

function ToolLogo({ provider }: { provider: string }) {
  return LOGO[provider]
    ? <img className="rv-tool" src={LOGO[provider]} alt="" width={16} height={16} />
    : <span className="rv-tool" aria-hidden>{(TOOL[provider] ?? provider).charAt(0)}</span>;
}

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

export function Cleanup({ workspaceId }: { workspaceId?: string | null }) {
  const [page, setPage] = useState<OrganisePage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [results, setResults] = useState<Record<string, ArchiveResult[]>>({});
  const [tab, setTab] = useState<"review" | "kept" | null>(null);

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

  const shown = tab ?? (page.groups.length || !page.decided.length ? "review" : "kept");

  return (
    <section className="rv" aria-label="Cleanup">
      <div className="rv-bar">
        <div className="rv-tabs" role="tablist" aria-label="Show">
          <button type="button" role="tab" aria-selected={shown === "review"} onClick={() => setTab("review")}>
            To review <span className="rv-tab-n">{page.enabled ? page.groups.length : 0}</span>
          </button>
          <button type="button" role="tab" aria-selected={shown === "kept"} onClick={() => setTab("kept")}>
            Kept <span className="rv-tab-n">{page.decided.length}</span>
          </button>
        </div>
        <label className="rv-switch">
          <span>
            {blockedByCompany ? "Turned off by your admin" : page.enabled ? "Checked weekly" : "Weekly check off"}
          </span>
          <span className="agent-switch">
            <input
              type="checkbox"
              role="switch"
              aria-label="Weekly check"
              checked={page.enabled}
              disabled={busy === "switch" || blockedByCompany}
              onChange={(e) => run("switch", () => api.setOrganise(e.target.checked, workspaceId), "Could not change this.")}
            />
            <span aria-hidden />
          </span>
        </label>
      </div>

      {error && <p className="act-card-error" role="alert">{error}</p>}

      {shown === "review" && (!page.enabled ? (
        <div className="rv-empty">
          <b>{blockedByCompany ? "Your company's admin has turned Cleanup off" : "Cleanup is off"}</b>
          <p>{blockedByCompany ? "Ask them to turn it on." : "Turn on the weekly check to look for documents saved more than once in Google Drive and Notion."}</p>
        </div>
      ) : page.groups.length === 0 ? (
        <div className="rv-empty">
          <b>{page.hidden ? "Nothing here you can review" : "Nothing to clean up"}</b>
          <p>Handbook checks again within a week.</p>
        </div>
      ) : (
        <ol className="rv-stack">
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
        </ol>
      ))}
      {shown === "review" && page.enabled && (page.hidden > 0 || page.more) && (
        <p className="rv-aside">
          {page.hidden > 0 &&
            `${page.hidden} more hold${page.hidden === 1 ? "s" : ""} documents you can't open, so ${page.hidden === 1 ? "it isn't" : "they aren't"} shown. `}
          {page.more && "More appear once you've gone through these."}
        </p>
      )}

      {shown === "kept" && (page.decided.length === 0 ? (
        <div className="rv-empty">
          <b>Nothing kept in the last 30 days</b>
          <p>When you keep one copy, it appears here, and you can archive the others.</p>
        </div>
      ) : (
        <>
          {needsArchive && (
            <div className="rv-note rv-archive-note">
              <span>
                <b>Archive</b> renames the other Drive copies &ldquo;Old –&rdquo; and moves them into an Archive folder
                beside them, as you. Nothing is deleted, and Restore undoes it.
              </span>
              {!page.google_connected && (
                <a href={connectUrl} className="button button-sm">Connect Google</a>
              )}
            </div>
          )}
          <ul className="rv-rows">
            {page.decided.map((g) => (
              <DecidedItem
                key={g.id}
                group={g}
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
        </>
      ))}
    </section>
  );
}

function OpenLink({ uri, title }: { uri: string | null; title: string }) {
  if (!uri) return null;
  return (
    <a href={uri} target="_blank" rel="noreferrer" className="rv-open" aria-label={`Open ${title}`}>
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
  // Each copy's own side of every sentence that differs, marked against the other side.
  const wording = (id: string) =>
    group.pairs.flatMap((p) => p.changed.flatMap(([x, y]) =>
      p.a === id ? [{ text: x, other: y }] : p.b === id ? [{ text: y, other: x }] : []))
      .filter((w, i, all) => all.findIndex((v) => v.text === w.text) === i);
  const differ = group.pairs.some((p) => p.changed.length > 0);
  const contained = group.pairs.some((p) => p.verdict === "contained");

  return (
    <li className="rv-card" style={{ ["--i" as string]: index }}>
      <div className="rv-card-head">
        <div>
          <p className="rv-kicker">{group.documents.length} copies{contained ? " · one is part of another" : ""}</p>
          <h3 className="rv-question">{group.documents[0].title}</h3>
        </div>
        {differ && <span className="rv-flag">Wording differs</span>}
      </div>
      {differ && <p className="rv-sub">The highlighted words differ. Check which is right before you keep one.</p>}

      <fieldset className="rv-choices" disabled={busy}>
        <legend className="rv-sr">Copy to keep</legend>
        {group.documents.map((d) => {
          const edited = when(d.last_modified);
          const lines = wording(d.id);
          return (
            <label key={d.id} className="rv-choice">
              <input type="radio" name={`keep-${group.id}`} checked={selected === d.id} onChange={() => onSelect(d.id)} />
              <span className="rv-choice-top">
                <ToolLogo provider={d.provider} />
                <span className="rv-choice-tool">{TOOL[d.provider] ?? d.provider}</span>
                <span className="rv-choice-pick" aria-hidden>{selected === d.id ? "Keeping" : "Keep this"}</span>
              </span>
              <b className="rv-choice-title">{d.title}</b>
              <small className="rv-choice-meta">
                {edited ? `Edited ${edited}` : "Edit date unknown"}
                {d.last_editor ? ` by ${d.last_editor}` : ""}
              </small>
              {lines.map((w, i) => (
                <span key={i} className="rv-choice-quote"><Marked text={w.text} other={w.other} /></span>
              ))}
              <OpenLink uri={d.uri} title={d.title} />
            </label>
          );
        })}
      </fieldset>

      <div className="rv-foot">
        <button type="button" className="rv-link" disabled={busy} onClick={onDismiss}>
          Not the same document
        </button>
        <button type="button" className="button button-sm" disabled={busy} onClick={() => onKeep(selected)}>
          {busy ? "Saving…" : "Keep selected copy"}
        </button>
      </div>
    </li>
  );
}

function DecidedItem({
  group, busy, canArchive, results, onArchive, onRestore,
}: {
  group: DecidedGroup;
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

  return (
    <li className="rv-kept">
      <div className="rv-kept-head">
        <ToolLogo provider={kept.provider} />
        <span className="rv-row-main">
          <b>{kept.title}</b>
          <small>
            Kept · {others.length} other cop{others.length === 1 ? "y" : "ies"}
            {archived ? ` · ${archived === others.length ? "all" : archived} archived` : ""}
          </small>
        </span>
        {toArchive.length > 0 && canArchive && (
          <button type="button" className="button button-secondary button-sm" disabled={busy} onClick={onArchive}>
            {busy ? "Archiving…" : `Archive ${toArchive.length === 1 ? "the other copy" : `${toArchive.length} copies`}`}
          </button>
        )}
      </div>
      <ul className="rv-copies">
        {others.map((d) => {
          const at = when(d.archived_at);
          return (
            <li key={d.id}>
              <ToolLogo provider={d.provider} />
              <span className="rv-row-main">
                <b>{d.title}</b>
                <small>
                  {at ? `Archived ${at}` : d.provider === "google" ? "Not archived" : "Archive it in Notion yourself"}
                </small>
              </span>
              <OpenLink uri={d.uri} title={d.title} />
              {d.archived_at && (
                <button type="button" className="rv-link" disabled={busy} onClick={() => onRestore(d.id)}>
                  Restore
                </button>
              )}
            </li>
          );
        })}
      </ul>
      {failed.length > 0 && (
        <ul className="rv-note is-warn rv-failed">
          {failed.map((r) => (
            <li key={r.id}><b>{r.title}</b>: {r.reason}</li>
          ))}
        </ul>
      )}
    </li>
  );
}
