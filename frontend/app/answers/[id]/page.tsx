"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";

import { AppShell } from "@/components/shell/AppShell";
import { PageHeader } from "@/components/shell/PageHeader";
import { PageLoader } from "@/components/shell/PageLoader";
import { AnswerFiles } from "@/components/admin/SuggestedAnswers";
import { api, type AskFriendAnswer } from "@/lib/api";
import { useMe } from "@/lib/useMe";

const STATUS: Record<AskFriendAnswer["status"], string> = {
  awaiting_friend: "Waiting for the colleague to agree.",
  awaiting_review: "Shared. Waiting for review.",
  approved: "Live. Handbook now answers this question from it.",
  declined: "Not shared.",
  rejected: "The reviewer decided not to add it.",
  removed: "Removed from Handbook.",
  expired: "Expired: nobody agreed in time.",
};

/**
 * One Ask a friend answer someone wants to save for everyone. The colleague who
 * wrote it decides here (Share / Don't share), the same as the Slack buttons;
 * the asker sees where it is. Anyone else gets "not found" from the API.
 */
export default function AnswerPage() {
  const { id } = useParams<{ id: string }>();
  const { me, loading } = useMe({ enforceSetupFlow: false });
  const [answer, setAnswer] = useState<AskFriendAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.askFriendAnswer(id).then(setAnswer).catch(() => setError("This answer isn't available."));
  }, [id]);

  async function decide(share: boolean) {
    setBusy(true);
    setError(null);
    try {
      await api.askFriendAnswerDecide(id, share);
      setAnswer(await api.askFriendAnswer(id));
    } catch {
      setError("This was already decided, or the ask has expired.");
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
          title="Save an answer for everyone"
          description={answer?.mine_to_decide
            ? `${answer.asker_name} asked Handbook this and you answered. If you share it, Handbook keeps your answer for ${answer.audience ?? "everyone"}, so the next person who asks gets it straight away. It's reviewed first.`
            : "A colleague's answer to a question Handbook couldn't answer."}
        />
        {error && <p className="act-card-error" role="alert">{error}</p>}
        {answer && (
          <section className="room-section gap-section">
            <div className="gap-item">
              <div className="gap-body answer-review">
                <span className="gap-item-question">&ldquo;{answer.question}&rdquo;</span>
                <span className="gap-item-meta muted">Answered by {answer.friend_name}</span>
                {answer.answer && <blockquote className="answer-quote">{answer.answer}</blockquote>}
                <AnswerFiles files={answer.files} />
                {answer.mine_to_decide && !!answer.files?.length && (
                  <p className="muted">The files are shared with it, and read only if you press Share.</p>
                )}
                <p className="muted">{STATUS[answer.status]}</p>
                {answer.mine_to_decide && (
                  <div className="gap-actions">
                    <button type="button" className="button button-sm" disabled={busy} onClick={() => decide(true)}>
                      Share
                    </button>
                    <button type="button" className="button button-secondary button-sm" disabled={busy}
                            onClick={() => decide(false)}>
                      Don&apos;t share
                    </button>
                  </div>
                )}
              </div>
            </div>
          </section>
        )}
      </main>
    </AppShell>
  );
}
