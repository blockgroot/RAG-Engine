"use client";

import { PageLoader } from "@/components/shell/PageLoader";
import { AppShell } from "@/components/shell/AppShell";
import { DuplicateGroups } from "@/components/admin/DuplicateGroups";
import { PageHeader } from "@/components/shell/PageHeader";
import { useMe } from "@/lib/useMe";

/**
 * Copies of the same document in company-wide sources, for an admin. The
 * switch lives here too, so it is in the sidebar. A space's copies go to that
 * space's owner, at /workspaces/<id>/organise.
 */
export default function OrganisePage() {
  const { me, loading } = useMe({ requireAdmin: true });

  if (loading || !me) {
    return <PageLoader />;
  }

  return (
    <AppShell me={me} variant="admin">
      <main className="page-wide studio-page stack">
        <PageHeader
          eyebrow="Company"
          title="Duplicates"
          description="Documents that are copies of each other. Keep the right one so people stop finding the old copy."
        />
        <DuplicateGroups />
      </main>
    </AppShell>
  );
}
