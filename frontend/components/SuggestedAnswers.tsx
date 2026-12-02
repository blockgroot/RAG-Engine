"use client";

/**
 * Colleagues' answers to questions Handbook couldn't answer, saved through Ask a
 * friend, for whoever approves this scope: the company's (admin, /admin/answers) or
 * a space's (owner, /workspaces/<id>/answers). The colleague already agreed to share.
 * Add to Handbook indexes it (the text may be edited, the files left out); Reject
 * drops it; a live one can be removed. Every file's text is viewable here.
 */

import { useEffect, useState } from "react";

import { ApiError, api, type AskFriendAnswer, type AskFriendFile } from "@/lib/api";

/** A file from the colleague's reply: what would be indexed, or why it can't be. */
export function AnswerFiles({ files }: { files?: AskFriendFile[] }) {
  if (!files?.length) return null;
  return (
    <ul className="answer-files">
      {files.map((f) => (
        <li key={f.name}>
          {f.error ? (
            <span className="muted">📎 {f.name}: {f.error} It won&apos;t be added.</span>
          ) : !f.read ? (
            <span className="muted">📎 {f.name}</span>
          ) : (
            <details>
              <summary>
                📎 {f.name} · {f.chars.toLocaleString()} characters read
                {f.truncated ? " (only the first part)" : ""}
              </summary>
              <blockquote className="answer-quote">{f.preview}{f.chars > f.preview.length ? " …" : ""}</blockquote>
            </details>
          )}
        </li>
      ))}
    </ul>
  );
}

function when(iso?: string) {
  return iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "";
}

export function SuggestedAnswers({ workspaceId }: { workspaceId?: string | null }) {
  const [answers, setAnswers] = useState<AskFriendAnswer[] | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  /** Answers whose files the approver left out. */
  const [noFiles, setNoFiles] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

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
  if (!answers.length) {
    return (
      <div className="gap-clear">
        <div>
          <b>No colleague answers yet</b>
          <p className="muted">
            When Handbook can&rsquo;t answer, people ask a colleague. If the colleague agrees to share
            their answer, it waits here for you to add it to Handbook.
          </p>
        </div>
      </div>
    );
  }
  const waiting = answers.filter((a) => a.status === "awaiting_review");
  const live = answers.filter((a) => a.status === "approved");

  return (
    <section className="room-section gap-section" aria-label="Colleague answers">
      <p className="hero-facts gap-summary">
        <b>{waiting.length}</b> waiting for you<span aria-hidden>·</span><b>{live.length}</b> in Handbook
      </p>
      {error && <p className="act-card-error" role="alert">{error}</p>}
      <ul className="gap-list">
        {waiting.map((a) => {
          const text = drafts[a.id] ?? a.answer;
          const readable = (a.files ?? []).some((f) => f.chars > 0);
          const withFiles = readable && !noFiles[a.id];
          const empty = !text.trim() && !withFiles;
          return (
            <li key={a.id} className="gap-item is-alerting">
              <div className="gap-body answer-review">
                <span className="gap-item-question">&ldquo;{a.question}&rdquo;</span>
                <span className="gap-item-meta muted">Answered by {a.friend_name} · {when(a.updated_at)}</span>
                {a.similar && (
                  <p className="gap-hint is-weak">
                    Very close to an answer already live: &ldquo;{a.similar.question}&rdquo;.
                  </p>
                )}
                <textarea className="input ask-friend-message" rows={4} maxLength={4000} value={text}
                          aria-label={`Answer to ${a.question}`} disabled={busy === a.id}
                          placeholder="Their reply was a file only. Add a line if it helps."
                          onChange={(e) => setDrafts({ ...drafts, [a.id]: e.target.value })} />
                <AnswerFiles files={a.files} />
                {readable && (
                  <label className="ask-friend-approve">
                    <input type="checkbox" checked={withFiles}
                           onChange={(e) => setNoFiles({ ...noFiles, [a.id]: !e.target.checked })} />
                    Add the files to Handbook too
                  </label>
                )}
                <div className="gap-actions">
                  <button type="button" className="button button-sm" disabled={busy === a.id || empty}
                          onClick={() => act(a.id, () => api.approveAnswer(a.id, { answer: text, files: withFiles }, workspaceId))}>
                    Add to Handbook
                  </button>
                  {a.similar && (
                    <button type="button" className="button button-secondary button-sm" disabled={busy === a.id || empty}
                            onClick={() => act(a.id, () => api.approveAnswer(a.id, { answer: text, replace: true, files: withFiles }, workspaceId))}>
                      Add and replace the old one
                    </button>
                  )}
                  <button type="button" className="button button-secondary button-sm" disabled={busy === a.id}
                          onClick={() => act(a.id, () => api.rejectAnswer(a.id, workspaceId))}>
                    Reject
                  </button>
                </div>
              </div>
            </li>
          );
        })}
        {live.map((a) => (
          <li key={a.id} className="gap-item">
            <details>
              <summary>
                <span className="gap-head">
                  <span className="gap-item-question">&ldquo;{a.question}&rdquo;</span>
                  <span className="gap-item-meta muted">
                    Live · answered by {a.friend_name}{a.edited ? " · edited" : ""} · {when(a.updated_at)}
                  </span>
                </span>
                <span className="gap-chevron" aria-hidden>›</span>
              </summary>
              <div className="gap-body answer-review">
                {a.answer && <blockquote className="answer-quote">{a.answer}</blockquote>}
                <AnswerFiles files={a.files} />
                <div className="gap-actions">
                  <button type="button" className="button button-secondary button-sm" disabled={busy === a.id}
                          onClick={() => act(a.id, () => api.removeAnswer(a.id, workspaceId))}>
                    Remove from Handbook
                  </button>
                </div>
              </div>
            </details>
          </li>
        ))}
      </ul>
    </section>
  );
}
