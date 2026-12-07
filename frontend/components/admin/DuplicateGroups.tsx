"use client";

/**
 * Organise duplicates, for whoever can fix a scope: company-wide copies for an
 * admin, a space's for its owner. The weekly run finds documents whose WORDS
 * match (not merely similar topics); here a person picks the copy to keep or
 * says they are not duplicates, which is never suggested again.
 *
 * Only groups the reviewer can open in full are listed; others are a count.
 * After "Keep", answers read the kept copy wherever both match
 * (`retrieval._prefer_kept`). Nothing is removed from a tool yet: the other
 * copies are linked so their owner can remove them there.
 */

import { useEffect, useState } from "react";

import { ApiError, api, type DuplicateDocument, type DuplicateGroup, type OrganisePage } from "@/lib/api/index";

const TOOL: Record<string, string> = { google: "Google Drive", notion: "Notion" };

function when(iso: string | null) {
  return iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "unknown";
}

type Kept = { kept: DuplicateDocument; others: DuplicateDocument[] };

export function DuplicateGroups({ workspaceId }: { workspaceId?: string | null }) {
  const [page, setPage] = useState<OrganisePage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [kept, setKept] = useState<Kept[]>([]);

  useEffect(() => {
    api
      .organise(workspaceId)
      .then(setPage)
      .catch(() => setError("Could not load this page."));
  }, [workspaceId]);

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
        const doc = group.documents.find((d) => d.id === keepId)!;
        setKept((prev) => [{ kept: doc, others: group.documents.filter((d) => d.id !== keepId) }, ...prev]);
      } else {
        await api.dismissDuplicates(ids, workspaceId);
      }
      setPage((prev) => prev && { ...prev, groups: prev.groups.filter((g) => g.id !== group.id) });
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

      {kept.map(({ kept: k, others }) => (
        <div key={k.id} className="dup-kept" role="status">
          <b>Keeping &ldquo;{k.title}&rdquo;.</b> Handbook now answers from it. Remove the other {others.length === 1 ? "copy" : "copies"} in{" "}
          {TOOL[k.provider] ?? k.provider}:{" "}
          {others.map((d, i) => (
            <span key={d.id}>
              {i > 0 && ", "}
              {d.uri ? <a href={d.uri} target="_blank" rel="noreferrer">{d.title}</a> : d.title}
            </span>
          ))}
        </div>
      ))}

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
