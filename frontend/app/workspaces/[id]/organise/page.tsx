"use client";

import { PageLoader } from "@/components/shell/PageLoader";
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";

import { AppShell } from "@/components/shell/AppShell";
import { Cleanup } from "@/components/admin/Cleanup";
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
          title="Cleanup"
          description="Copies, conflicting figures and old versions in this space. Sort them out, and members find the right one."
        />
        <Cleanup workspaceId={workspaceId} />
      </main>
    </AppShell>
  );
}
