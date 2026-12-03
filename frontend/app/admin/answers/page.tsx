"use client";

import { AppShell } from "@/components/shell/AppShell";
import { PageHeader } from "@/components/shell/PageHeader";
import { PageLoader } from "@/components/shell/PageLoader";
import { SuggestedAnswers } from "@/components/admin/SuggestedAnswers";
import { useMe } from "@/lib/useMe";

/**
 * Company-wide colleague answers from Ask a friend: waiting for the admin to add to
 * Handbook, and the ones already answering questions (removable). A space's are its
 * owner's, at /workspaces/<id>/answers.
 */
export default function AnswersPage() {
  const { me, loading } = useMe({ requireAdmin: true });
  if (loading || !me) return <PageLoader />;
  return (
    <AppShell me={me} variant="admin">
      <main className="page-wide studio-page stack">
        <PageHeader
          eyebrow="Company"
          title="Colleague answers"
          description="Answers colleagues shared when Handbook couldn't answer a question, with any files they attached. Add one and Handbook answers the next person who asks directly. Remove it any time."
        />
        <SuggestedAnswers />
      </main>
    </AppShell>
  );
}
