"use client";

/**
 * Shared answers: what the colleague already agreed to share, for the scope's approver
 * (admin: /admin/answers; space owner: /workspaces/<id>/answers). Add indexes the
 * (editable) text and, unless left out, the files; Reject drops it; a live one can be removed.
 */

import { useEffect, useState } from "react";

import { ApiError, api, type AskFriendAnswer, type AskFriendFile } from "@/lib/api/index";

/** A file from the colleague's reply: what would be indexed, or why it can't be. */
export function AnswerFiles({ files }: { files?: AskFriendFile[] }) {
  if (!files?.length) return null;
  return (
    <ul className="rv-files">
      {files.map((f) => (
        <li key={f.name} className={f.error ? "is-bad" : undefined}>
          {f.read && !f.error ? (
            <details>
              <summary>
                <FileIcon />
                <b>{f.name}</b>
                <small>{f.chars.toLocaleString()} characters{f.truncated ? ", first part only" : ""} · Preview</small>
              </summary>
              <p className="rv-file-preview">{f.preview}{f.chars > f.preview.length ? " …" : ""}</p>
            </details>
          ) : (
            <span className="rv-file-row">
              <FileIcon />
              <b>{f.name}</b>
              {f.error && <small>{f.error} It won&apos;t be added.</small>}
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

function FileIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z M14 3v5h5" stroke="currentColor"
            strokeWidth="1.8" strokeLinejoin="round" />
    </svg>
  );
}

function when(iso?: string) {
  return iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "";
}

function initials(name: string) {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase() || "?";
}

export function SuggestedAnswers({ workspaceId }: { workspaceId?: string | null }) {
  const [answers, setAnswers] = useState<AskFriendAnswer[] | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  /** Answers whose files the approver left out. */
  const [noFiles, setNoFiles] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<"waiting" | "live" | null>(null);

  function load() {
    api.reviewAnswers(workspaceId)
      .then((r) => setAnswers(r.answers))
      .catch(() => { setAnswers([]); setError("Couldn't load the answers. Reload the page, or check you own this space."); });
  }

  useEffect(load, [workspaceId]);


  async function act(id: string, run: () => Promise<unknown>) {
    setBusy(id);
    setError(null);
    try {
      await run();
      load();
    } catch (e) {
      setError(e instanceof ApiError && e.message === "not_open"
        ? "Someone already decided this one."
        : e instanceof ApiError && e.message === "index_failed"
          ? "Couldn't add it to Handbook just now. Try again."
          : "Something went wrong. Try again.");
    } finally {
      setBusy(null);
    }
  }

  if (answers === null) return <p className="muted">Loading…</p>;
  if (error && !answers.length) return <p className="act-card-error" role="alert">{error}</p>;
  const waiting = answers.filter((a) => a.status === "awaiting_review");
  const live = answers.filter((a) => a.status === "approved");
  // Open on what needs the reviewer; once that is empty, on what is live.
  const shown = tab ?? (waiting.length || !live.length ? "waiting" : "live");

  return (
    <section className="rv" aria-label="Shared answers">
      <div className="rv-tabs" role="tablist" aria-label="Show">
        <button type="button" role="tab" aria-selected={shown === "waiting"} onClick={() => setTab("waiting")}>
          Waiting for you <span className="rv-tab-n">{waiting.length}</span>
        </button>
        <button type="button" role="tab" aria-selected={shown === "live"} onClick={() => setTab("live")}>
          In Handbook <span className="rv-tab-n">{live.length}</span>
        </button>
      </div>
      {error && <p className="act-card-error" role="alert">{error}</p>}

      {shown === "waiting" && (waiting.length === 0 ? (
        <div className="rv-empty">
          <b>Nothing waiting</b>
          <p>
            When Handbook can&rsquo;t answer, people ask a colleague. If the colleague agrees to share
            their answer, it waits here for you to add it to Handbook.
          </p>
        </div>
      ) : (
        <ol className="rv-stack">
          {waiting.map((a, i) => {
            const text = drafts[a.id] ?? a.answer;
            const readable = (a.files ?? []).some((f) => f.chars > 0);
            const withFiles = readable && !noFiles[a.id];
            const empty = !text.trim() && !withFiles;
            return (
              <li key={a.id} className="rv-card" style={{ ["--i" as string]: i }}>
                <div className="rv-card-head">
                  <div>
                    <p className="rv-kicker">Question</p>
                    <h3 className="rv-question">{a.question}</h3>
                  </div>
                  {a.similar && <span className="rv-flag">Similar answer live</span>}
                </div>
                {a.similar && (
                  <p className="rv-sub">
                    Already in Handbook: &ldquo;{a.similar.question}&rdquo;. Add this one beside it, or replace it.
                  </p>
                )}
                <div className="rv-tile">
                  <span className="rv-choice-top">
                    <span className="rv-face is-small" aria-hidden>{initials(a.friend_name)}</span>
                    <span className="rv-choice-tool"><b>{a.friend_name}</b> · {when(a.updated_at)}</span>
                    <span className="rv-choice-pick" aria-hidden>Editable</span>
                  </span>
                  <textarea className="rv-answer" rows={3} maxLength={4000} value={text}
                            aria-label={`Answer to ${a.question}`} disabled={busy === a.id}
                            placeholder="Their reply was a file only. Add a line if it helps."
                            onChange={(e) => setDrafts({ ...drafts, [a.id]: e.target.value })} />
                  <AnswerFiles files={a.files} />
                  {readable && (
                    <label className="rv-check">
                      <input type="checkbox" checked={withFiles}
                             onChange={(e) => setNoFiles({ ...noFiles, [a.id]: !e.target.checked })} />
                      Add the files to Handbook too
                    </label>
                  )}
                </div>
                <div className="rv-foot">
                  <button type="button" className="rv-link" disabled={busy === a.id}
                          onClick={() => act(a.id, () => api.rejectAnswer(a.id, workspaceId))}>
                    Reject
                  </button>
                  <span className="rv-foot-end">
                    {a.similar && (
                      <button type="button" className="button button-secondary button-sm" disabled={busy === a.id || empty}
                              onClick={() => act(a.id, () => api.approveAnswer(a.id, { answer: text, replace: true, files: withFiles }, workspaceId))}>
                        Replace the old one
                      </button>
                    )}
                    <button type="button" className="button button-sm" disabled={busy === a.id || empty}
                            onClick={() => act(a.id, () => api.approveAnswer(a.id, { answer: text, files: withFiles }, workspaceId))}>
                      {busy === a.id ? "Saving…" : "Add to Handbook"}
                    </button>
                  </span>
                </div>
              </li>
            );
          })}
        </ol>
      ))}

      {shown === "live" && (live.length === 0 ? (
        <div className="rv-empty">
          <b>None in Handbook yet</b>
          <p>Answers you add appear here. Remove one any time and Handbook stops using it.</p>
        </div>
      ) : (
        <ul className="rv-rows">
          {live.map((a) => (
            <li key={a.id}>
              <details>
                <summary>
                  <span className="rv-face is-small" aria-hidden>{initials(a.friend_name)}</span>
                  <span className="rv-row-main">
                    <b>{a.question}</b>
                    <small>{a.friend_name}{a.edited ? " · edited" : ""} · {when(a.updated_at)}</small>
                  </span>
                  <span className="rv-row-more" aria-hidden>Show</span>
                </summary>
                <div className="rv-row-body">
                  {a.answer && <p className="rv-quote">{a.answer}</p>}
                  <AnswerFiles files={a.files} />
                  <button type="button" className="rv-link is-danger" disabled={busy === a.id}
                          onClick={() => act(a.id, () => api.removeAnswer(a.id, workspaceId))}>
                    Remove from Handbook
                  </button>
                </div>
              </details>
            </li>
          ))}
        </ul>
      ))}
    </section>
  );
}
