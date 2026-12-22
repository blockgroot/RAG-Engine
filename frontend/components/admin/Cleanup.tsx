"use client";

/**
 * Cleanup (code: organise), for whoever can fix a scope: company-wide copies for
 * an admin, a space's for its owner. The weekly run finds documents whose WORDS
 * match (not merely similar topics); here a person picks the copy to keep or
 * says they are not the same, which is never suggested again.
 *
 * Only groups the reviewer can open in full are listed; others are a count.
 * After "Keep", answers read the kept copy wherever both match
 * (`retrieval._prefer_kept`), and the group moves to "Kept". Then the reviewer
 * is ASKED whether to move the other copies to Trash in their tool: only on
 * their "Yes", one file at a time, as themselves (their own Google / Notion sign-in);
 * "No" keeps them, and Kept still offers it later. Nothing is removed unasked.
 *
 * Conflicts: two different documents stating different figures. Nothing is
 * kept; the reviewer fixes the wrong one in its tool (the card goes once that
 * syncs), moves the wrong one to Trash (asked first), or says it is not a
 * conflict. Old versions: titles equal but for a year or version; "Mark
 * outdated" keeps the newer one, like a copy, then asks about the older.
 *
 * Possibly outdated: ONE file with no twin, unedited for a year and unused in
 * answers for 90 days (`organise/stale.py`): "Still current" hides it for a
 * year; Move to Trash asks first, like the rest.
 *
 * Owner first (`organise/owners.py`): an item whose files all have one owner who
 * is a member waits on that owner, who sees it at /cleanup (`mine`) with the same
 * buttons; the reviewer sees "Waiting on …", and after 14 days it is theirs too.
 * A file Handbook can't trash (only its owner can) may be removed from Handbook
 * only: it stays in its tool, sync skips it, and Kept can undo it.
 *
 * Laid out like Suggestions: tabs (copies, conflicts, old versions, possibly outdated, kept). A group's copies
 * sit side by side as choices, each with its own wording where they differ, so
 * comparing and picking are one step.
 */

import { useEffect, useRef, useState } from "react";

import {
  ApiError, MINE, api, type ConflictNotice, type ConflictPair, type DecidedGroup, type DuplicateDocument,
  type DuplicateGroup, type OrganisePage, type OutdatedPair, type Waiting,
} from "@/lib/api/index";

type Tab = "review" | "conflicts" | "outdated" | "stale" | "kept";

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

/** The owner's page has no switch, kept list or hidden count. */
const MINE_DEFAULTS = {
  enabled: true, company_enabled: true, decided: [], conflicts: [], hidden: 0, more: false, removed: [],
};

export function Cleanup({ workspaceId, mine = false }: { workspaceId?: string | null; mine?: boolean }) {
  const scope = mine ? MINE : workspaceId;
  const load = async () => ({ ...MINE_DEFAULTS, ...(await api.organise(scope)) }) as OrganisePage;
  const [page, setPage] = useState<OrganisePage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [tab, setTab] = useState<Tab | null>(null);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [said, setSaid] = useState<string | null>(null);

  useEffect(() => {
    load().then(setPage).catch(() => setError("Could not load this page."));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope]);

  // Back from Google's sign-in (a full-page trip): say how it went, once.
  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    const tool = TOOL[q.get("linked") ?? q.get("link_error") ?? ""];
    if (tool && q.has("linked")) setSaid(`${tool} connected. Choose Move to Trash again to finish.`);
    if (tool && q.has("link_error")) {
      setError(q.get("link_error") === "google"
        ? "Google sign-in didn't finish. Use your own work Google account."
        : "Notion sign-in didn't finish. Pick the Notion workspace your company connected.");
    }
    if (q.has("linked") || q.has("link_error")) window.history.replaceState(null, "", window.location.pathname);
  }, []);

  async function run(key: string, work: () => Promise<unknown>, failed: string) {
    setBusy(key);
    setError(null);
    try {
      await work();
      setPage(await load());
    } catch (err) {
      setError(err instanceof ApiError ? err.message : failed);
    } finally {
      setBusy(null);
    }
  }

  /** A decision, then (once saved) the question about removing what it replaced. */
  function decideThenAsk(key: string, work: () => Promise<unknown>, next: Ask) {
    run(key, async () => { await work(); setSaid(null); setAsk(next); }, "Could not save that.");
  }

  async function trash(docs: DuplicateDocument[]) {
    setBusy("trash");
    setError(null);
    const moved: string[] = [];
    const failed: string[] = [];
    for (const d of docs) {
      try {
        await api.removeDocument(d.id, scope);
        moved.push(d.title);
      } catch (err) {
        failed.push(`${d.title}: ${err instanceof ApiError ? err.message : "not moved"}`);
      }
    }
    setAsk(null);
    setSaid(moved.length ? `Moved to Trash: ${moved.join(", ")}. Restore from the tool's Trash within 30 days if needed.` : null);
    setError(failed.length ? `Not moved — ${failed.join("; ")}` : null);
    try { setPage(await load()); } catch { /* the next load shows it */ }
    setBusy(null);
  }

  async function forget(docs: DuplicateDocument[]) {
    setBusy("trash");
    setError(null);
    const done: string[] = [];
    const failed: string[] = [];
    for (const d of docs) {
      try {
        await api.removeFromHandbook(d.id, scope);
        done.push(d.title);
      } catch (err) {
        failed.push(`${d.title}: ${err instanceof ApiError ? err.message : "not removed"}`);
      }
    }
    setAsk(null);
    setSaid(done.length ? `Removed from Handbook: ${done.join(", ")}. ${done.length === 1 ? "It stays" : "They stay"} in the tool; undo under Kept.` : null);
    setError(failed.length ? `Not removed — ${failed.join("; ")}` : null);
    try { setPage(await load()); } catch { /* the next load shows it */ }
    setBusy(null);
  }

  if (!page) {
    return error ? <p className="act-card-error" role="alert">{error}</p> : <p className="muted">Loading…</p>;
  }

  const blockedByCompany = !!workspaceId && !page.company_enabled;

  const counts: Record<Tab, number> = {
    review: page.groups.length, conflicts: page.conflicts.length + (page.notices?.length ?? 0), outdated: page.outdated.length, stale: page.stale.length,
    kept: page.decided.length + page.removed.length,
  };
  const shown: Tab = tab ?? (["review", "conflicts", "outdated", "stale", "kept"] as Tab[]).find((t) => counts[t]) ?? "review";
  const TABS = ([["review", "Copies"], ["conflicts", "Conflicts"], ["outdated", "Old versions"], ["stale", "Possibly outdated"], ["kept", "Kept"]] as [Tab, string][])
    .filter(([t]) => !mine || t !== "kept");
  const finding = shown !== "kept";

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
        {!mine && <label className="rv-switch">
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
        </label>}
      </div>

      {error && <p className="act-card-error" role="alert">{error}</p>}
      {said && <p className="rv-said" role="status">{said}</p>}
      {ask && (
        <TrashAsk
          ask={ask}
          connected={page.connected}
          connectUrl={(tool) => api.organiseConnectUrl(tool, scope)}
          busy={busy === "trash"}
          onYes={(docs) => trash(docs)}
          onHandbookOnly={mine ? undefined : (docs) => forget(docs)}
          onNo={() => setAsk(null)}
        />
      )}

      {finding && !page.enabled ? (
        <div className="rv-empty">
          <b>{blockedByCompany ? "Your company's admin has turned Cleanup off" : "Cleanup is off"}</b>
          <p>{blockedByCompany ? "Ask them to turn it on." : "Turn on the weekly check to find copies, conflicting figures and old versions in Google Drive and Notion."}</p>
        </div>
      ) : finding && counts[shown] === 0 ? (
        <div className="rv-empty">
          <b>{mine ? "Nothing of yours to tidy up" : { review: "No copies", conflicts: "No conflicting figures", outdated: "No old versions", stale: "Nothing possibly outdated", kept: "" }[shown]}</b>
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
              onDismiss={() => run(c.id, () => api.dismissDuplicates(c.documents.map((d) => d.id), scope), "Could not save that.")}
              onRemove={(d) => { setSaid(null); setAsk({ lead: `Remove ${d.title}? ${c.documents.find((x) => x.id !== d.id)?.title} stays.`, docs: [d] }); }}
            />
          ))}
          {page.notices?.map((n, i) => <NoticeItem key={n.id} notice={n} index={page.conflicts.length + i} />)}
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
              onMark={() => decideThenAsk(o.id, () => api.keepDuplicate(o.documents.map((d) => d.id), o.documents[1].id, scope),
                { lead: `Marked outdated: answers now use ${o.documents[1].title}.`, docs: [o.documents[0]] })}
              onDismiss={() => run(o.id, () => api.dismissDuplicates(o.documents.map((d) => d.id), scope), "Could not save that.")}
            />
          ))}
        </ol>
      )}

      {shown === "stale" && page.enabled && counts.stale > 0 && (
        <>
          <p className="rv-sub">
            No similar document exists, but these haven&rsquo;t been edited in a year and no answer has used them
            in 90 days. Check whether they&rsquo;re still right.
          </p>
          <ul className="rv-rows">
            {page.stale.map((d) => (
              <StaleItem
                key={d.id}
                doc={d}
                busy={busy === d.id}
                onKeep={() => run(d.id, () => api.stillCurrent(d.id, scope), "Could not save that.")}
                onRemove={() => { setSaid(null); setAsk({ lead: `${d.title} looks outdated.`, docs: [d] }); }}
              />
            ))}
          </ul>
        </>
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
              onKeep={(id) => decideThenAsk(g.id, () => api.keepDuplicate(g.documents.map((d) => d.id), id, scope),
                { lead: `Kept ${g.documents.find((d) => d.id === id)?.title}: answers now use it.`, docs: g.documents.filter((d) => d.id !== id) })}
              onDismiss={() => run(g.id, () => api.dismissDuplicates(g.documents.map((d) => d.id), scope), "Could not save that.")}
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

      {shown === "kept" && page.removed.length > 0 && (
        <ul className="rv-rows">
          {page.removed.map((r) => (
            <li key={`${r.provider}:${r.external_id}`} className="rv-kept">
              <div className="rv-kept-head">
                <ToolLogo provider={r.provider} />
                <span className="rv-row-main">
                  <b>{r.title ?? "Untitled"}</b>
                  <small>Removed from Handbook {when(r.removed_at)} · still in {TOOL[r.provider] ?? r.provider}</small>
                </span>
                <button type="button" className="rv-link" disabled={busy === r.external_id}
                  onClick={() => run(r.external_id, () => api.restoreRemoved(r.provider, r.external_id, scope), "Could not undo that.")}>
                  {busy === r.external_id ? "Saving…" : "Undo"}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {shown === "kept" && (page.decided.length === 0 ? (page.removed.length > 0 ? null : (
        <div className="rv-empty">
          <b>Nothing kept in the last 30 days</b>
          <p>When you keep one copy or mark an old version, it appears here. Any copy still in Google Drive or Notion can be moved to Trash from here.</p>
        </div>
      )) : (
          <ul className="rv-rows">
            {page.decided.map((g) => (
              <DecidedItem key={g.id} group={g}
                onRemove={(d) => { setSaid(null); setAsk({ lead: `${d.title} was replaced by ${g.documents[0].title}.`, docs: [d] }); }} />
            ))}
          </ul>
      ))}
    </section>
  );
}

/** An item its owner decides first: who, since when, and whether it's now the reviewer's too. */
function WaitingNote({ w }: { w?: Waiting | null }) {
  if (!w) return null;
  return (
    <p className="rv-aside">
      {w.both
        ? (w.escalated
          ? `Its owners, ${w.owner}, were asked to sort it out 14 days ago. You can decide now.`
          : `Its owners, ${w.owner}, were asked on ${when(w.since)} to sort it out together. You're asked if it's still open in 14 days.`)
        : w.escalated
          ? `Its owner, ${w.owner}, hasn't decided in 14 days. You can decide now.`
          : `Waiting on its owner, ${w.owner}, since ${when(w.since)}. You're asked if they don't decide in 14 days.`}
    </p>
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
      <WaitingNote w={group.waiting} />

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

function DecidedItem({ group, onRemove }: { group: DecidedGroup; onRemove: (d: DuplicateDocument) => void }) {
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
              <small>Still in {TOOL[d.provider] ?? d.provider}</small>
            </span>
            {TRASHABLE.has(d.provider) && (
              <button type="button" className="rv-link rv-trash" onClick={() => onRemove(d)}>Move to Trash</button>
            )}
            <OpenLink uri={d.uri} title={d.title} />
          </li>
        ))}
      </ul>
    </li>
  );
}

/** One document beside another: its tool, title, last edit and, where given,
 * its own side of each sentence that differs. Not a choice: just to compare. */
function Side({ doc, label, lines, onRemove }: {
  doc: DuplicateDocument; label: string; lines: { text: string; other: string }[]; onRemove?: () => void;
}) {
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
      <span className="rv-side-foot">
        <OpenLink uri={doc.uri} title={doc.title} />
        {onRemove && (
          <button type="button" className="rv-link rv-trash" onClick={onRemove} aria-label={`Remove ${doc.title}`}>
            Remove this one
          </button>
        )}
      </span>
    </div>
  );
}

function ConflictItem({ pair, index, busy, onDismiss, onRemove }: {
  pair: ConflictPair; index: number; busy: boolean; onDismiss: () => void; onRemove: (d: DuplicateDocument) => void;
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
        People may be told either. Correct the wrong one in its tool (this goes once the change syncs), or remove it.
      </p>
      <WaitingNote w={pair.waiting} />
      <div className="rv-choices">
        <Side doc={a} label="Says" lines={pair.conflicts.map(([x, y]) => ({ text: x, other: y }))}
          onRemove={TRASHABLE.has(a.provider) ? () => onRemove(a) : undefined} />
        <Side doc={b} label="Says" lines={pair.conflicts.map(([x, y]) => ({ text: y, other: x }))}
          onRemove={TRASHABLE.has(b.provider) ? () => onRemove(b) : undefined} />
      </div>
      <div className="rv-foot">
        <button type="button" className="rv-link" disabled={busy} onClick={onDismiss}>
          {busy ? "Saving…" : "Not a conflict"}
        </button>
      </div>
    </li>
  );
}

/** The owner's file disagrees with a colleague's file. Only their own side is
 * shown; the colleague's file is not (they may not be able to open it). */
function NoticeItem({ notice, index }: { notice: ConflictNotice; index: number }) {
  const d = notice.document;
  return (
    <li className="rv-card" style={{ ["--i" as string]: index }}>
      <div className="rv-card-head">
        <div>
          <p className="rv-kicker">Different figures</p>
          <h3 className="rv-question">{d.title}</h3>
        </div>
      </div>
      <p className="rv-sub">
        {notice.colleague} has a file that gives different figures for this. Talk to them and agree which is right,
        then correct the file that's wrong. This goes once the change syncs.
      </p>
      <div className="rv-choices">
        <div className="rv-choice rv-side">
          <span className="rv-choice-top">
            <ToolLogo provider={d.provider} />
            <span className="rv-choice-tool">{TOOL[d.provider] ?? d.provider}</span>
            <span className="rv-choice-pick">Your file says</span>
          </span>
          <b className="rv-choice-title">{d.title}</b>
          {notice.lines.map((line, i) => <span key={i} className="rv-choice-quote">{line}</span>)}
          <span className="rv-side-foot"><OpenLink uri={d.uri} title={d.title} /></span>
        </div>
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
        {pair.changes.length > 0 && "The highlighted words changed. "}
        Marked outdated, answers use {newer.title} instead. You&rsquo;ll be asked whether to move the old file to Trash.
      </p>
      <WaitingNote w={pair.waiting} />
      <div className="rv-choices">
        <Side doc={old} label="Older" lines={pair.changes.map(([o, n]) => ({ text: o, other: n }))} />
        <Side doc={newer} label="Newer" lines={pair.changes.map(([o, n]) => ({ text: n, other: o }))} />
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

/** A lone file nobody edits or uses: still right (hidden for a year), or Trash (asked first). */
function StaleItem({ doc, busy, onKeep, onRemove }: {
  doc: DuplicateDocument; busy: boolean; onKeep: () => void; onRemove: () => void;
}) {
  const edited = doc.last_modified
    ? new Date(doc.last_modified).toLocaleDateString(undefined, { month: "short", year: "numeric" })
    : null;
  return (
    <li className="rv-kept">
      <div className="rv-kept-head">
        <ToolLogo provider={doc.provider} />
        <span className="rv-row-main">
          <b>{doc.title}</b>
          <small>
            {TOOL[doc.provider] ?? doc.provider} · last edited {edited ?? "over a year ago"}
            {doc.last_editor ? ` by ${doc.last_editor}` : ""} · not used in answers for 90 days
          </small>
        </span>
        <OpenLink uri={doc.uri} title={doc.title} />
        <button type="button" className="rv-link" disabled={busy} onClick={onKeep}>
          {busy ? "Saving…" : "Still current"}
        </button>
        {TRASHABLE.has(doc.provider) && (
          <button type="button" className="rv-link rv-trash" disabled={busy} onClick={onRemove}>Move to Trash</button>
        )}
      </div>
      <WaitingNote w={doc.waiting} />
    </li>
  );
}

/** Tools Handbook can move a file to Trash in (as the reviewer). */
const TRASHABLE = new Set(["google", "notion"]);

type Ask = { lead: string; docs: DuplicateDocument[] };

/** The question after a decision: move these to Trash? Only "Yes" removes, one
 * file at a time, as the reviewer; a file in a tool Handbook can't trash is
 * named for them to remove there. */
function TrashAsk({ ask, connected: signedIn, connectUrl, busy, onYes, onNo, onHandbookOnly }: {
  ask: Ask; connected: Record<string, boolean>; connectUrl: (tool: string) => string; busy: boolean;
  onYes: (docs: DuplicateDocument[]) => void; onNo: () => void;
  /** The reviewer (not an owner): forget them in Handbook, leaving them in the tool. */
  onHandbookOnly?: (docs: DuplicateDocument[]) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  // Asked about the card just decided, which may be far down: bring the question into view.
  useEffect(() => { box.current?.scrollIntoView({ behavior: "smooth", block: "center" }); }, [ask]);
  const can = ask.docs.filter((d) => TRASHABLE.has(d.provider));
  const elsewhere = ask.docs.filter((d) => !TRASHABLE.has(d.provider));
  const one = can.length === 1;
  // One tool per question: copies share their tool, and a conflict side or old file is one file.
  const tool = can[0]?.provider ?? "";
  const connected = !!signedIn[tool];
  return (
    <div className="rv-ask" role="alertdialog" aria-labelledby="rv-ask-q" ref={box}>
      <p className="rv-sub">{ask.lead}</p>
      {can.length > 0 ? (
        <>
          <b id="rv-ask-q">
            Move {one ? (tool === "notion" ? "this page" : "this file") : `these ${can.length} ${tool === "notion" ? "pages" : "files"}`} to Trash in {TOOL[tool]}?
          </b>
          <ul className="rv-ask-list">
            {can.map((d) => <li key={d.id}><ToolLogo provider={d.provider} /> {d.title}</li>)}
          </ul>
          <p className="rv-sub">
            Handbook moves {one ? "it" : "them"} as you, and stops using {one ? "it" : "them"}. You can restore from
            {tool === "notion" ? " Notion" : " Drive"}&rsquo;s Trash for 30 days.
          </p>
        </>
      ) : (
        <b id="rv-ask-q">Nothing here Handbook can move to Trash.</b>
      )}
      {elsewhere.length > 0 && (
        <p className="rv-sub">
          Remove {elsewhere.map((d) => d.title).join(", ")} in {TOOL[elsewhere[0].provider] ?? elsewhere[0].provider} yourself.
        </p>
      )}
      <div className="rv-foot">
        <button type="button" className="rv-link" disabled={busy} onClick={onNo}>
          {can.length ? `No, keep ${one ? "it" : "them"}` : "Close"}
        </button>
        {onHandbookOnly && can.length > 0 && (
          <button type="button" className="rv-link" disabled={busy} onClick={() => onHandbookOnly(can)}
            title="Handbook stops using it now; it stays in the tool for its owner to remove">
            Remove from Handbook only
          </button>
        )}
        {can.length > 0 && (connected ? (
          <button type="button" className="button button-sm button-danger" disabled={busy} onClick={() => onYes(can)}>
            {busy ? "Moving…" : "Yes, move to Trash"}
          </button>
        ) : (
          <a className="button button-sm" href={connectUrl(tool)}>Connect {TOOL[tool]} to continue</a>
        ))}
      </div>
      {!connected && can.length > 0 && (
        <p className="rv-aside">
          {tool === "notion"
            ? "Once, with your own Notion account: share the pages Handbook may move, in your company's workspace."
            : "Once, with your own Google account: Drive then decides what you may move."}
        </p>
      )}
    </div>
  );
}
