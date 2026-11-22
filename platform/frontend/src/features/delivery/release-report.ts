/** The release report's route, shape and verdict colour (see `ReleaseReport.tsx`). */
import type { Operation } from "@/api/capabilities";
import type { Tone } from "@/components/status";

export interface ReleaseReportOut {
  status: "available" | "unavailable";
  reason?: string | null;
  commit_sha?: string | null;
  version_no?: number | null;
  verdict?: string | null;
  markdown?: string | null;
}

export const RELEASE_REPORT_OP =
  "GET /api/v1/projects/{project_id}/release-report" satisfies Operation;

/** Ready is the only verdict without open items; anything unrecognised is shown as it is. */
export function verdictTone(verdict: string | null | undefined): Tone {
  const text = (verdict ?? "").toLowerCase();
  if (text.startsWith("not ready")) return "fail";
  if (text === "ready") return "ok";
  return "warn";
}
