"use client";

/**
 * Cleanup (code: organise), for whoever can fix a scope: company-wide copies for
 * an admin, a space's for its owner. The weekly run finds documents whose WORDS
 * match (not merely similar topics); here a person picks the copy to keep or
 * says they are not the same, which is never suggested again.
 *
 * Only groups the reviewer can open in full are listed; others are a count.
 * After "Keep", answers read the kept copy wherever both match
 * (`retrieval._prefer_kept`), and the group moves to "Kept": a list of the other
 * copies, each linked, for the reviewer to remove in its tool. Handbook only
 * suggests; it changes nothing in Drive or Notion.
 *
 * Conflicts: two different documents stating different figures. Nothing is
 * kept; the reviewer fixes the wrong one in its tool (the card goes once that
 * syncs) or says it is not a conflict. Old versions: titles equal but for a
 * year or version; "Mark outdated" keeps the newer one, like a copy.
 *
 * Laid out like Suggestions: tabs (copies, conflicts, old versions, kept). A group's copies
 * sit side by side as choices, each with its own wording where they differ, so
 * comparing and picking are one step.
 */

import { useEffect, useState } from "react";

import {
  ApiError, api, type ConflictPair, type DecidedGroup, type DuplicateDocument,
  type DuplicateGroup, type OrganisePage, type OutdatedPair,
} from "@/lib/api/index";

type Tab = "review" | "conflicts" | "outdated" | "kept";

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
  const [tab, setTab] = useState<Tab | null>(null);

  useEffect(() => {
    api.organise(workspaceId).then(setPage).catch(() => setError("Could not load this page."));
  }, [workspaceId]);

  async function run(key: string, work: () => Promise<unknown>, failed: string) {
    setBusy(key);
    setError(null);
    try {
      await work();
      setPage(await api.organise(workspaceId));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : failed);
    } finally {
      setBusy(null);
    }
  }

  if (!page) {
    return error ? <p className="act-card-error" role="alert">{error}</p> : <p className="muted">Loading…</p>;
  }

  const blockedByCompany = !!workspaceId && !page.company_enabled;

  const counts: Record<Tab, number> = {
    review: page.groups.length, conflicts: page.conflicts.length, outdated: page.outdated.length, kept: page.decided.length,
  };
  const shown: Tab = tab ?? (["review", "conflicts", "outdated", "kept"] as Tab[]).find((t) => counts[t]) ?? "review";
  const TABS: [Tab, string][] = [["review", "Copies"], ["conflicts", "Conflicts"], ["outdated", "Old versions"], ["kept", "Kept"]];
  const finding = shown === "review" || shown === "conflicts" || shown === "outdated";

  return (
    <section className="rv" aria-label="Cleanup">
      <div className="rv-bar">
        <div className="rv-tabs" role="tablist" aria-label="Show">
          {TABS.map(([t, label]) => (
            <button key={t} type="button" role="tab" aria-selected={shown === t} onClick={() => setTab(t)}>
              {label} <span className="rv-tab-n">{counts[t]}</span>
            </button>
          ))}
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

      {finding && !page.enabled ? (
        <div className="rv-empty">
          <b>{blockedByCompany ? "Your company's admin has turned Cleanup off" : "Cleanup is off"}</b>
          <p>{blockedByCompany ? "Ask them to turn it on." : "Turn on the weekly check to find copies, conflicting figures and old versions in Google Drive and Notion."}</p>
        </div>
      ) : finding && counts[shown] === 0 ? (
        <div className="rv-empty">
          <b>{{ review: "No copies", conflicts: "No conflicting figures", outdated: "No old versions", kept: "" }[shown]}</b>
          <p>Handbook checks again within a week.</p>
        </div>
      ) : null}

      {shown === "conflicts" && page.enabled && counts.conflicts > 0 && (
        <ol className="rv-stack">
          {page.conflicts.map((c, i) => (
            <ConflictItem
              key={c.id}
              pair={c}
              index={i}
              busy={busy === c.id}
              onDismiss={() => run(c.id, () => api.dismissDuplicates(c.documents.map((d) => d.id), workspaceId), "Could not save that.")}
            />
          ))}
        </ol>
      )}

      {shown === "outdated" && page.enabled && counts.outdated > 0 && (
        <ol className="rv-stack">
          {page.outdated.map((o, i) => (
            <OutdatedItem
              key={o.id}
              pair={o}
              index={i}
              busy={busy === o.id}
              onMark={() => run(o.id, () => api.keepDuplicate(o.documents.map((d) => d.id), o.documents[1].id, workspaceId), "Could not save that.")}
              onDismiss={() => run(o.id, () => api.dismissDuplicates(o.documents.map((d) => d.id), workspaceId), "Could not save that.")}
            />
          ))}
        </ol>
      )}

      {shown === "review" && page.enabled && counts.review > 0 && (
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
      )}
      {finding && page.enabled && (page.hidden > 0 || page.more) && (
        <p className="rv-aside">
          {page.hidden > 0 &&
            `${page.hidden} more hold${page.hidden === 1 ? "s" : ""} documents you can't open, so ${page.hidden === 1 ? "it isn't" : "they aren't"} shown. `}
          {page.more && "More appear once you've gone through these."}
        </p>
      )}

      {shown === "kept" && (page.decided.length === 0 ? (
        <div className="rv-empty">
          <b>Nothing kept in the last 30 days</b>
          <p>When you keep one copy or mark an old version, it appears here with links to the others, to remove in their tool.</p>
        </div>
      ) : (
          <ul className="rv-rows">
            {page.decided.map((g) => <DecidedItem key={g.id} group={g} />)}
          </ul>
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

function DecidedItem({ group }: { group: DecidedGroup }) {
  const [kept, ...others] = group.documents;
  return (
    <li className="rv-kept">
      <div className="rv-kept-head">
        <ToolLogo provider={kept.provider} />
        <span className="rv-row-main">
          <b>{kept.title}</b>
          <small>
            {group.outdated
              ? `Newer version · replaces ${others.length} older`
              : `Kept · ${others.length} other cop${others.length === 1 ? "y" : "ies"}`}
          </small>
        </span>
        <OpenLink uri={kept.uri} title={kept.title} />
      </div>
      <ul className="rv-copies">
        {others.map((d) => (
          <li key={d.id}>
            <ToolLogo provider={d.provider} />
            <span className="rv-row-main">
              <b>{d.title}</b>
              <small>Remove it in {TOOL[d.provider] ?? d.provider} when you&rsquo;re ready</small>
            </span>
            <OpenLink uri={d.uri} title={d.title} />
          </li>
        ))}
      </ul>
    </li>
  );
}

/** One document beside another: its tool, title, last edit and, where given,
 * its own side of each sentence that differs. Not a choice: just to compare. */
function Side({ doc, label, lines }: { doc: DuplicateDocument; label: string; lines: { text: string; other: string }[] }) {
  const edited = when(doc.last_modified);
  return (
    <div className="rv-choice rv-side">
      <span className="rv-choice-top">
        <ToolLogo provider={doc.provider} />
        <span className="rv-choice-tool">{TOOL[doc.provider] ?? doc.provider}</span>
        <span className="rv-choice-pick">{label}</span>
      </span>
      <b className="rv-choice-title">{doc.title}</b>
      <small className="rv-choice-meta">
        {edited ? `Edited ${edited}` : "Edit date unknown"}
        {doc.last_editor ? ` by ${doc.last_editor}` : ""}
      </small>
      {lines.map((w, i) => (
        <span key={i} className="rv-choice-quote"><Marked text={w.text} other={w.other} /></span>
      ))}
      <OpenLink uri={doc.uri} title={doc.title} />
    </div>
  );
}

function ConflictItem({ pair, index, busy, onDismiss }: {
  pair: ConflictPair; index: number; busy: boolean; onDismiss: () => void;
}) {
  const [a, b] = pair.documents;
  return (
    <li className="rv-card" style={{ ["--i" as string]: index }}>
      <div className="rv-card-head">
        <div>
          <p className="rv-kicker">Different figures</p>
          <h3 className="rv-question">{a.title} and {b.title}</h3>
        </div>
      </div>
      <p className="rv-sub">
        People may be told either. Correct the wrong one in its tool; this goes once the change syncs.
      </p>
      <div className="rv-choices">
        <Side doc={a} label="Says" lines={pair.conflicts.map(([x, y]) => ({ text: x, other: y }))} />
        <Side doc={b} label="Says" lines={pair.conflicts.map(([x, y]) => ({ text: y, other: x }))} />
      </div>
      <div className="rv-foot">
        <button type="button" className="rv-link" disabled={busy} onClick={onDismiss}>
          {busy ? "Saving…" : "Not a conflict"}
        </button>
      </div>
    </li>
  );
}

function OutdatedItem({ pair, index, busy, onMark, onDismiss }: {
  pair: OutdatedPair; index: number; busy: boolean; onMark: () => void; onDismiss: () => void;
}) {
  const [old, newer] = pair.documents;
  return (
    <li className="rv-card" style={{ ["--i" as string]: index }}>
      <div className="rv-card-head">
        <div>
          <p className="rv-kicker">Newer version exists</p>
          <h3 className="rv-question">{old.title}</h3>
        </div>
      </div>
      <p className="rv-sub">
        Marked outdated, answers use {newer.title} instead; remove the old file in its tool when you&rsquo;re ready.
      </p>
      <div className="rv-choices">
        <Side doc={old} label="Older" lines={[]} />
        <Side doc={newer} label="Newer" lines={[]} />
      </div>
      <div className="rv-foot">
        <button type="button" className="rv-link" disabled={busy} onClick={onDismiss}>
          Still current
        </button>
        <button type="button" className="button button-sm" disabled={busy} onClick={onMark}>
          {busy ? "Saving…" : "Mark outdated"}
        </button>
      </div>
    </li>
  );
}
