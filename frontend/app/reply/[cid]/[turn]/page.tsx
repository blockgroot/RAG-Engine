"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";

import { AppShell } from "@/components/shell/AppShell";
import { PageHeader } from "@/components/shell/PageHeader";
import { PageLoader } from "@/components/shell/PageLoader";
import { ApiError, api, type AskFriendReplyPage } from "@/lib/api";
import { useMe } from "@/lib/useMe";

/**
 * The email's "Answer in Handbook": the colleague the note went to writes the
 * answer here. It reaches the asker at once; sharing sends it to review too.
 * Anyone else gets "not available" from the API.
 */
export default function ReplyPage() {
  const { cid, turn } = useParams<{ cid: string; turn: string }>();
  const turnIndex = Number(turn);
  const { me, loading } = useMe({ enforceSetupFlow: false });
  const [ask, setAsk] = useState<AskFriendReplyPage | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.askFriendReply(cid, turnIndex).then(setAsk)
      .catch(() => setError("This question isn't available. It may have expired, or it was sent to someone else."));
  }, [cid, turnIndex]);

  async function send(share: boolean) {
    setBusy(true);
    setError(null);
    try {
      await api.askFriendReplyAnswer(cid, turnIndex, text, share);
      setAsk(await api.askFriendReply(cid, turnIndex));
    } catch (e) {
      setError(e instanceof ApiError && e.message === "already_answered"
        ? "You already answered this one."
        : "Couldn't send it. Try again.");
    } finally {
      setBusy(false);
    }
  }

  if (loading || !me) return <PageLoader />;

  return (
    <AppShell me={me} variant="app">
      <main className="page-wide studio-page stack">
        <PageHeader
          eyebrow="Ask a friend"
          title={ask ? `${ask.asker_name} asked you a question` : "Answer a question"}
          description={ask ? "Handbook couldn't answer this. Your answer goes straight to them." : undefined}
        />
        {error && <p className="act-card-error" role="alert">{error}</p>}
        {ask && (
          <section className="room-section gap-section">
            <div className="gap-item">
              <div className="gap-body answer-review">
                <span className="gap-item-question">&ldquo;{ask.question}&rdquo;</span>
                {ask.answered ? (
                  <>
                    <blockquote className="answer-quote">{ask.answer}</blockquote>
                    <p className="muted">
                      Sent to {ask.asker_name}.
                      {ask.shared && ` It's being reviewed before Handbook shares it with ${ask.audience}.`}
                    </p>
                  </>
                ) : (
                  <>
                    <textarea className="input ask-friend-message" rows={6} maxLength={4000} value={text}
                              aria-label="Your answer" disabled={busy}
                              placeholder="Write your answer"
                              onChange={(e) => setText(e.target.value)} />
                    <div className="gap-actions">
                      <button type="button" className="button button-sm" disabled={busy || !text.trim()}
                              onClick={() => send(true)}>
                        Send and share with {ask.audience}
                      </button>
                      <button type="button" className="button button-secondary button-sm"
                              disabled={busy || !text.trim()} onClick={() => send(false)}>
                        Send to {ask.asker_name} only
                      </button>
                    </div>
                    <p className="muted">
                      Shared answers are reviewed first, then Handbook answers the next person who asks.
                    </p>
                  </>
                )}
              </div>
            </div>
          </section>
        )}
      </main>
    </AppShell>
  );
}
