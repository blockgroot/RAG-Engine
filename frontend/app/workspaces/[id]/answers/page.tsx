"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";

import { AppShell } from "@/components/shell/AppShell";
import { PageHeader } from "@/components/shell/PageHeader";
import { PageLoader } from "@/components/shell/PageLoader";
import { SuggestedAnswers } from "@/components/admin/SuggestedAnswers";
import { api } from "@/lib/api";
import { useMe } from "@/lib/useMe";

/** The space's colleague answers, for its OWNER only (the API refuses anyone else). */
export default function SpaceAnswersPage() {
  const { id: workspaceId } = useParams<{ id: string }>();
  const { me, loading } = useMe({ enforceSetupFlow: false });
  const [name, setName] = useState<string | null>(null);

  useEffect(() => {
    api.getWorkspace(workspaceId).then((w) => setName(w.name)).catch(() => setName(null));
  }, [workspaceId]);

  if (loading || !me) return <PageLoader />;
  return (
    <AppShell me={me} variant="app">
      <main className="page-wide studio-page stack">
        <PageHeader
          eyebrow={name ? `Space · ${name}` : "Space"}
          title="Colleague answers"
          description="Answers this space's members got from colleagues when Handbook couldn't answer, shared with their agreement. Add one and Handbook answers it for everyone in this space. Remove it any time."
        />
        <SuggestedAnswers workspaceId={workspaceId} />
      </main>
    </AppShell>
  );
}
