"use client";

import { PageLoader } from "@/components/shell/PageLoader";
import { AppShell } from "@/components/shell/AppShell";
import { Cleanup } from "@/components/admin/Cleanup";
import { PageHeader } from "@/components/shell/PageHeader";
import { useMe } from "@/lib/useMe";

/**
 * Cleanup: repeated documents in company-wide sources, for an admin. The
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
          title="Cleanup"
          description="Copies, conflicting figures and old versions in Google Drive and Notion. Sort them out, and people find the right one."
        />
        <Cleanup />
      </main>
    </AppShell>
  );
}
