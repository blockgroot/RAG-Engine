"use client";

import { PageLoader } from "@/components/shell/PageLoader";
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";

import { AppShell } from "@/components/shell/AppShell";
import { GapTopics } from "@/components/admin/GapTopics";
import { PageHeader } from "@/components/shell/PageHeader";
import { api } from "@/lib/api";
import { useMe } from "@/lib/useMe";

/**
 * The space's version of /admin/feedback: what its members could not get answered,
 * for its OWNER only (the API refuses anyone else). Reached from the bell,
 * which names the topic, like the company page is for admins.
 */
export default function SpaceFeedbackPage() {
  const { id: workspaceId } = useParams<{ id: string }>();
  const { me, loading } = useMe({ enforceSetupFlow: false });
  const [name, setName] = useState<string | null>(null);

  useEffect(() => {
    api.getWorkspace(workspaceId).then((w) => setName(w.name)).catch(() => setName(null));
  }, [workspaceId]);

  if (loading || !me) {
    return (
      <PageLoader />
    );
  }

  return (
    <AppShell me={me} variant="app">
      <main className="page-wide studio-page stack">
        <PageHeader
          eyebrow={name ? `Space · ${name}` : "Space"}
          title="What we couldn’t answer"
          description="Topics this space's members asked about and couldn't get answered, or got an answer they marked wrong. Each is a document worth adding to the space."
        />
        <GapTopics workspaceId={workspaceId} />
      </main>
    </AppShell>
  );
}
