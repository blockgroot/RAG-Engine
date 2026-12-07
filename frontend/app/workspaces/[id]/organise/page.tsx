"use client";

import { PageLoader } from "@/components/shell/PageLoader";
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";

import { AppShell } from "@/components/shell/AppShell";
import { DuplicateGroups } from "@/components/admin/DuplicateGroups";
import { PageHeader } from "@/components/shell/PageHeader";
import { api } from "@/lib/api";
import { useMe } from "@/lib/useMe";

/**
 * The space's version of /admin/organise, for its OWNER only (the API refuses
 * anyone else). Reached from the bell. The owner can only turn it off here.
 */
export default function SpaceOrganisePage() {
  const { id: workspaceId } = useParams<{ id: string }>();
  const { me, loading } = useMe({ enforceSetupFlow: false });
  const [name, setName] = useState<string | null>(null);

  useEffect(() => {
    api.getWorkspace(workspaceId).then((w) => setName(w.name)).catch(() => setName(null));
  }, [workspaceId]);

  if (loading || !me) {
    return <PageLoader />;
  }

  return (
    <AppShell me={me} variant="app">
      <main className="page-wide studio-page stack">
        <PageHeader
          eyebrow={name ? `Space · ${name}` : "Space"}
          title="Duplicates"
          description="Documents in this space that are copies of each other. Keep the right one so members stop finding the old copy."
        />
        <DuplicateGroups workspaceId={workspaceId} />
      </main>
    </AppShell>
  );
}
