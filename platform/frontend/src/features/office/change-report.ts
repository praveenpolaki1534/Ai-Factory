/** The change report of a modernize or feature run (15 §20), served by the reports API
 * (13 §2.24) once the worker has written it, seconds after the run ends. */
import { useQuery } from "@tanstack/react-query";

import { canTry, useEndpoint } from "@/api/capabilities";
import { isRecord } from "@/api/client";
import { projectPath, request, seg } from "@/api/request";

/** Run kinds that end with a change report. */
export const CHANGE_REPORT_KINDS: ReadonlySet<string> = new Set(["modernize", "feature"]);

/** How long to look for a report after the run ended: 24 polls, 5 s apart. */
const MAX_POLLS = 24;

interface ReportItem {
  id: string;
  run_id: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface ChangeReportSummary {
  filesChanged: number;
  linesAdded: number;
  linesRemoved: number;
}

function count(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

export function summaryOf(item: ReportItem): ChangeReportSummary {
  return {
    filesChanged: count(item.metadata.files_changed),
    linesAdded: count(item.metadata.lines_added),
    linesRemoved: count(item.metadata.lines_removed),
  };
}

/** The run's stored change report: listed while the panel is shown, its Markdown fetched only
 * when the person opens it. */
export function useChangeReport(projectId: string, runId: string, open: boolean) {
  const list = useEndpoint("GET /api/v1/projects/{project_id}/reports");
  const detail = useEndpoint("GET /api/v1/projects/{project_id}/reports/{report_id}");
  const served = canTry(list) && canTry(detail);
  const item = useQuery({
    queryKey: ["project", projectId, "change-report", runId],
    queryFn: async ({ signal }) => {
      const page = await request<{ items: ReportItem[] }>(
        "GET",
        projectPath(projectId, "/reports"),
        { query: { type: "change_report", limit: 50 }, signal },
      );
      return page.items.find((r) => r.run_id === runId) ?? null;
    },
    enabled: served && projectId !== "",
    refetchInterval: (query) =>
      query.state.data || query.state.dataUpdateCount >= MAX_POLLS ? false : 5_000,
  });
  const reportId = item.data?.id ?? null;
  const markdown = useQuery({
    queryKey: ["project", projectId, "change-report", runId, reportId],
    queryFn: async ({ signal }) => {
      const report = await request<{ content: unknown }>(
        "GET",
        projectPath(projectId, `/reports/${seg(reportId ?? "")}`),
        { signal },
      );
      const content = report.content;
      return isRecord(content) && typeof content.markdown === "string" ? content.markdown : "";
    },
    enabled: open && served && reportId !== null,
    staleTime: Infinity,
  });
  return { served, item, markdown };
}
