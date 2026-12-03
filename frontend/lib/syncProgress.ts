import type { JobRecord } from "./api";

export function syncPhaseHeadline(job: JobRecord | undefined): string {
  const phase = job?.phase;
  if (phase === "listing") return "Looking at what's there…";
  if (phase === "preparing") return "Opening the next page…";
  if (phase === "contextualizing") return "Adding search context…";
  if (phase === "embedding") return "Indexing for search…";
  if (phase === "enriching") return "Improving search quality…";
  return "Updating…";
}

/** What one synced item is called in each tool, for "12 of 40 issues done". */
const SYNC_UNIT: Record<string, [string, string]> = {
  notion: ["page", "pages"],
  google: ["file", "files"],
  slack: ["conversation", "conversations"],
  linear: ["issue", "issues"],
};

export function syncPagesDetail(job: JobRecord | undefined, provider?: string): string {
  const [one, many] = SYNC_UNIT[provider ?? ""] ?? ["page", "pages"];
  const total = job?.total_documents ?? null;
  const done = job?.processed_documents ?? 0;
  if (job?.phase === "listing") {
    return `Checking for ${many} that are new or changed.`;
  }
  if (total != null && total > 0) {
    const current = Math.min(total, done + 1);
    if (done < total) {
      return `${done} of ${total} ${many} done · working on ${one} ${current}`;
    }
    return `${done} of ${total} ${many} done.`;
  }
  if (total === 0) return "No changes since the last sync — finishing up.";
  if (job?.status === "queued") return "Waiting for the sync worker…";
  return "This can take a few minutes for large folders.";
}

export function updateCompleteMessage(job: JobRecord | undefined): string {
  const docCount = job?.doc_count;
  if (docCount != null && docCount > 0) {
    return `Updated · ${docCount} page${docCount === 1 ? "" : "s"}`;
  }
  if (job?.total_documents === 0) {
    // Zero pages to work on means nothing is new or changed since the last
    // sync -- after a reconnect that is the normal case, not a problem.
    return "Up to date · No changes since the last sync. You can ask questions now.";
  }
  return "Already up to date";
}

export function syncPercent(job: JobRecord | undefined): number | null {
  const total = job?.total_documents ?? null;
  if (total == null || total <= 0) return null;
  const done = job?.processed_documents ?? 0;
  return Math.min(100, Math.round((done / total) * 100));
}

/** The newest job of each connection, by connection id. */
export function latestJobByConnection(jobs: JobRecord[]): Record<string, JobRecord> {
  const latest: Record<string, JobRecord> = {};
  for (const job of jobs) {
    const current = latest[job.connection_id];
    if (!current || job.created_at > current.created_at) latest[job.connection_id] = job;
  }
  return latest;
}
