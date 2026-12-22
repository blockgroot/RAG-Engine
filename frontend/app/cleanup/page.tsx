"use client";

import { PageLoader } from "@/components/shell/PageLoader";
import { AppShell } from "@/components/shell/AppShell";
import { Cleanup } from "@/components/admin/Cleanup";
import { PageHeader } from "@/components/shell/PageHeader";
import { useMe } from "@/lib/useMe";

/**
 * A file owner's own Cleanup: copies, old versions and unused files Cleanup
 * asks THEM about because they own them (any member; the bell links here).
 */
export default function MyCleanupPage() {
  const { me, loading } = useMe();

  if (loading || !me) {
    return <PageLoader />;
  }

  return (
    <AppShell me={me}>
      <main className="page-wide studio-page stack">
        <PageHeader
          eyebrow="Your files"
          title="Cleanup"
          description="Copies, conflicting figures, old versions and files nobody uses, among files you own in Google Drive and Notion. You know them best, so you decide."
        />
        <Cleanup mine />
      </main>
    </AppShell>
  );
}
