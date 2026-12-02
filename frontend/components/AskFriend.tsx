"use client";

import { useEffect, useState } from "react";
import {
  api, ApiError, type AskFriendPerson, type AskFriendSent, type AskFriendSlack,
} from "@/lib/api";

import { FriendIcon } from "./ModeIcons";

/** A server refusal in plain words; a rate-limit message is already plain. */
function plain(e: unknown): string {
  if (!(e instanceof ApiError)) return "Something went wrong. Try again.";
  switch (e.message) {
    case "not_found": return "This answer can't be sent any more. Reload the chat.";
    case "not_in_scope": return "That person isn't in this space.";
    case "not_a_member": return "You're not a member of this space.";
    case "draft_failed": return "Couldn't write the message. Try again.";
    case "note_invalid": return "The message is empty or too long.";
    default: return e.status === 429 ? e.message : "Something went wrong. Try again.";
  }
}

/** Under the Slack choice: why it can't be picked. */
const SLACK_NOTE: Record<Exclude<AskFriendSlack, "ready" | "connect">, string> = {
  absent: "Not in your Slack",
  off: "Slack isn't connected here",
};

/**
 * "No answer found" → send one colleague a note about this chat plus the
 * question. The AI writes the note; the asker checks and may edit it, then it
 * goes by Slack (a DM from their OWN account, after a one-time "Connect Slack")
 * or email. One colleague per question. A Slack reply comes back as a
 * notification and as the "replied" line here.
 */
export function AskFriend({
  conversationId,
  question,
  workspaceId,
  model,
  turnIndex,
  sent: storedSent,
}: {
  conversationId: string;
  question: string;
  workspaceId?: string | null;
  model?: string | null;
  turnIndex?: number;
  sent?: AskFriendSent | null;
}) {
  const [sent, setSent] = useState<AskFriendSent | null>(storedSent ?? null);
  const [open, setOpen] = useState(false);
  const [people, setPeople] = useState<AskFriendPerson[] | null>(null);
  const [recipient, setRecipient] = useState("");
  const [via, setVia] = useState<"slack" | "email">("email");
  const [slack, setSlack] = useState<AskFriendSlack>("off");
  const [needsApproval, setNeedsApproval] = useState(false);
  const [approved, setApproved] = useState(false);
  const [checking, setChecking] = useState(false);
  /** Bumped when the tab regains focus after "Connect Slack", to check again. */
  const [recheck, setRecheck] = useState(0);
  const [note, setNote] = useState<string | null>(null);
  const [drafting, setDrafting] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [failedVia, setFailedVia] = useState<"slack" | "email" | null>(null);
  /** Sending again after an unknown outcome: the asker accepted a possible duplicate. */
  const [resending, setResending] = useState(false);

  useEffect(() => setSent(storedSent ?? null), [storedSent]);

  useEffect(() => {
    if (!open || people) return;
    api.askFriendPeople(workspaceId)
      .then((r) => setPeople(r.people))
      .catch(() => setError("Couldn't load people. Try again."));
  }, [open, people, workspaceId]);

  useEffect(() => {
    if (!recipient) return;
    let live = true;
    setChecking(true);
    setFailedVia(null);
    setError(null);
    api.askFriendCheck({ conversationId, question, recipientUserId: recipient, workspaceId, turnIndex })
      .then((r) => {
        if (!live) return;
        setNeedsApproval(r.needs_approval);
        setSlack(r.slack);
        setVia((v) => (r.slack === "ready" ? "slack" : r.slack === "connect" ? v : "email"));
      })
      .catch((e) => live && setError(plain(e)))
      .finally(() => live && setChecking(false));
    return () => {
      live = false;
    };
  }, [recipient, conversationId, question, workspaceId, turnIndex, recheck]);

  // After "Connect Slack" in another tab, coming back checks again.
  useEffect(() => {
    if (!open || slack !== "connect") return;
    const again = () => setRecheck((n) => n + 1);
    window.addEventListener("focus", again);
    return () => window.removeEventListener("focus", again);
  }, [open, slack]);

  const person = people?.find((p) => p.user_id === recipient);
  const toName = sent?.to_name ?? person?.name ?? "they";

  if (sent && sent.status === "unknown" && !resending) {
    return (
      <div className="ask-friend-failed" role="status">
        <span>
          We couldn&apos;t confirm the message reached {sent.to_name}. Check with them before
          sending again.
        </span>
        {sent.to_user_id && (
          <button type="button" className="chat-chart-hint" onClick={() => {
            setResending(true);
            setOpen(true);
            setRecipient(sent.to_user_id ?? "");
          }}>
            Send again anyway
          </button>
        )}
      </div>
    );
  }
  if (sent && sent.status === "sending") {
    return <p className="ask-friend-sent">Sending to {sent.to_name}…</p>;
  }
  if (sent && sent.replied_at) {
    const markSeen = () => {
      if (typeof turnIndex === "number" && !sent.reply_seen) {
        setSent({ ...sent, reply_seen: true });
        api.askFriendSeen(conversationId, turnIndex).catch(() => {});
      }
    };
    if (sent.reply_text) {
      return (
        <>
          <p className="ask-friend-sent">{sent.to_name} answered:</p>
          <blockquote className="answer-quote">{sent.reply_text}</blockquote>
          <ShareStatus sent={sent} />
        </>
      );
    }
    return (
      <>
        <p className="ask-friend-sent">
          {sent.to_name} replied on Slack
          {sent.reply_link && (
            <>
              {" · "}
              <a href={sent.reply_link} target="_blank" rel="noopener noreferrer" onClick={markSeen}>
                View in Slack
              </a>
            </>
          )}
        </p>
        <ShareStatus sent={sent} />
      </>
    );
  }
  if (sent && !resending) {
    return (
      <>
        <p className="ask-friend-sent">
          Sent to {sent.to_name} via {sent.via === "slack" ? "Slack" : "email"} ✓
          {sent.via === "slack"
            ? " We'll let you know when they reply."
            : " If they answer in Handbook, it shows here and we'll let you know. A reply by email goes to your inbox."}
        </p>
      </>
    );
  }

  async function write() {
    setDrafting(true);
    setError(null);
    try {
      const r = await api.askFriendDraft({
        conversationId, question, recipientUserId: recipient, workspaceId, turnIndex, model,
        confirmResend: resending,
      });
      setNote(r.note);
    } catch (e) {
      setError(plain(e));
    } finally {
      setDrafting(false);
    }
  }

  async function send(channel: "slack" | "email") {
    if (note === null) return;
    setSending(true);
    setError(null);
    setFailedVia(null);
    try {
      const r = await api.askFriendSend({
        conversationId, question, recipientUserId: recipient, workspaceId, turnIndex,
        via: channel, note, approvePrivate: approved, confirmResend: resending,
      });
      setResending(false);
      setSent(r.sent);
    } catch (e) {
      if (e instanceof ApiError && e.status === 502) {
        setFailedVia(channel);
      } else if (e instanceof ApiError && e.message === "already_sent") {
        setError("This question was already sent to a colleague.");
        setOpen(false);
      } else if (e instanceof ApiError && e.message === "approval_required") {
        setNeedsApproval(true);
        setError("Please confirm sharing private information first.");
      } else if (e instanceof ApiError && e.message.startsWith("slack_")) {
        const state = e.message.slice("slack_".length) as AskFriendSlack;
        setSlack(state);
        if (state !== "connect") setVia("email");
        setError(state === "connect"
          ? "Connect your Slack first, then send."
          : `${toName} can't be reached on Slack. Send by email instead.`);
      } else {
        setError(plain(e));
      }
    } finally {
      setSending(false);
    }
  }

  function close() {
    setOpen(false);
    setResending(false);
    setNote(null);
  }

  if (!open) {
    return (
      <button type="button" className="chat-chart-hint" onClick={() => setOpen(true)}>
        <FriendIcon /> Ask a friend
      </button>
    );
  }

  const slackPicked = via === "slack";
  const busy = checking || drafting || sending;
  const canWrite = !!recipient && !busy && (!slackPicked || slack === "ready");
  const canSend = canWrite && note !== null && note.trim() !== "" && (!needsApproval || approved);

  return (
    <div className="ask-friend-panel">
      <div className="ask-friend-head">
        <strong>Ask a colleague</strong>
        <span>
          Handbook writes a short note about this chat. You check it, then it goes
          {slackPicked ? " from your Slack" : ""} with your question.
        </span>
      </div>
      <label className="ask-friend-field">
        <span>Send to</span>
        <select className="input ask-friend-select" value={recipient}
                onChange={(e) => { setRecipient(e.target.value); setApproved(false); }}
                disabled={!people || busy || note !== null}>
          <option value="">{people ? (people.length ? "Pick a colleague" : "No one else here") : "Loading…"}</option>
          {people?.map((p) => (
            <option key={p.user_id} value={p.user_id}>
              {p.name === p.email ? p.email : `${p.name} (${p.email})`}
            </option>
          ))}
        </select>
      </label>
      {recipient && (
        <div className="ask-friend-field">
          <span id="ask-friend-via">Send by</span>
          <div className="ask-friend-via" role="radiogroup" aria-labelledby="ask-friend-via">
            <button type="button" role="radio" aria-checked={slackPicked}
                    disabled={(slack !== "ready" && slack !== "connect") || busy}
                    onClick={() => setVia("slack")}>
              Slack
            </button>
            <button type="button" role="radio" aria-checked={!slackPicked}
                    disabled={busy} onClick={() => setVia("email")}>
              Email
            </button>
          </div>
          {checking ? (
            <span className="ask-friend-note">Checking…</span>
          ) : slack === "connect" ? (
            <span className="ask-friend-note">
              To send from your own Slack,{" "}
              <a href={api.askFriendSlackConnectUrl()} target="_blank" rel="noopener noreferrer">
                connect Slack
              </a>{" "}
              once.
            </span>
          ) : (
            slack !== "ready" && <span className="ask-friend-note">{SLACK_NOTE[slack]}</span>
          )}
        </div>
      )}
      {note !== null && (
        <div className="ask-friend-review">
          <span className="ask-friend-review-label">Your message</span>
          <textarea className="input ask-friend-message" value={note} rows={6}
                    maxLength={4000} disabled={sending} aria-label="Your message"
                    onChange={(e) => setNote(e.target.value)} />
          <p className="ask-friend-question"><strong>Question:</strong> {question}</p>
        </div>
      )}
      {note !== null && needsApproval && (
        <label className="ask-friend-approve">
          <input type="checkbox" checked={approved} onChange={(e) => setApproved(e.target.checked)} />
          The message includes information from private documents you can access
          that {toName} can&apos;t open. I approve sending it.
        </label>
      )}
      {failedVia ? (
        <div className="ask-friend-failed" role="alert">
          <span>Failed to send.</span>
          <button type="button" className="button button-secondary button-sm" disabled={sending} onClick={() => send(failedVia)}>
            Send again
          </button>
          {failedVia === "slack" && (
            <button type="button" className="button button-secondary button-sm" disabled={sending}
                    onClick={() => { setVia("email"); void send("email"); }}>
              Send by email instead
            </button>
          )}
        </div>
      ) : (
        <div className="ask-friend-actions">
          <button type="button" className="button button-secondary button-sm" onClick={close} disabled={sending}>
            Cancel
          </button>
          {note === null ? (
            <button type="button" className="button button-sm" disabled={!canWrite} onClick={write}>
              {drafting ? "Writing…" : "Write message"}
            </button>
          ) : (
            <button type="button" className="button button-sm" disabled={!canSend} onClick={() => send(via)}>
              {sending ? "Sending…" : resending ? "Send again anyway" : "Send"}
            </button>
          )}
        </div>
      )}
      {error && <p className="ask-friend-error" role="alert">{error}</p>}
    </div>
  );
}

/** Whether the colleague's answer went to be shared with everyone (offered on Slack, or shared on the answer page). */
function ShareStatus({ sent }: { sent: AskFriendSent }) {
  if (!sent.answer_id) return null;
  return (
    <p className="ask-friend-sent">
      {sent.reply_text
        ? `${sent.to_name} shared their answer with everyone; it's reviewed before it goes live.`
        : `${sent.to_name} was asked whether to share their answer with everyone; it's reviewed before it goes live.`} <a href={`/answers/${sent.answer_id}`}>See where it is</a>
    </p>
  );
}

