/**
 * The release report of the project's current version (`GET /release-report`,
 * `aifp/exports/release_report.py`): the verdict the recorded evidence supports, and the gates,
 * stories, findings and checks it was computed from. The same text is the export's
 * `delivery/RELEASE_REPORT.md`. The route is newer than the generated schema, so it uses
 * `request()` with this type.
 */
import { useQuery } from "@tanstack/react-query";

import { canTry, useEndpoint } from "@/api/capabilities";
import { projectPath, request } from "@/api/request";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { Markdown } from "@/features/architecture/Markdown";
import {
  RELEASE_REPORT_OP,
  type ReleaseReportOut,
  verdictTone,
} from "@/features/delivery/release-report";

export function ReleaseReport({ projectId }: { projectId: string }) {
  const available = useEndpoint(RELEASE_REPORT_OP);
  const query = useQuery({
    queryKey: ["project", projectId, "release-report"] as const,
    queryFn: ({ signal }) =>
      request<ReleaseReportOut>("GET", projectPath(projectId, "/release-report"), { signal }),
    enabled: canTry(available) && projectId !== "",
    staleTime: 30_000,
  });
  const report = query.data;
  return (
    <section
      aria-label="Release report"
      className="space-y-3 rounded-xl border border-border bg-card p-5 text-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-semibold">Release report</h2>
        {report?.status === "available" && report.verdict ? (
          <StatusBadge tone={verdictTone(report.verdict)} label={report.verdict} />
        ) : null}
      </div>
      {available === "missing" ? (
        <WaitingOnBackend
          compact
          operation={RELEASE_REPORT_OP}
          feature="The release report"
          phase="P9"
        />
      ) : query.isPending ? (
        <Skeleton className="h-24" />
      ) : query.isError ? (
        <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
      ) : report?.status === "available" && report.markdown ? (
        <div className="max-h-[32rem] overflow-y-auto rounded-lg border border-border p-4">
          <Markdown source={report.markdown} />
        </div>
      ) : (
        <p className="text-muted-foreground">
          {report?.reason ?? "No release report was recorded for this version."}
        </p>
      )}
    </section>
  );
}
