/**
 * What a run's checks found (`GET /projects/{id}/findings`) and one gate's stored result
 * (`GET /projects/{id}/gates/{gate_result_id}`). The findings endpoint is not in the generated
 * schema yet, so its shape is written here from `quality.py` (FindingOut).
 */
import { useQuery } from "@tanstack/react-query";

import { canTry, type Operation, useEndpoint } from "@/api/capabilities";
import { isRecord } from "@/api/client";
import type { GateDetail, Paged } from "@/api/contract";
import { projectPath, request, seg } from "@/api/request";
import { projectUrl } from "@/app/shell/current-project";
import type { Tone } from "@/components/status";

export const FINDINGS_OP: Operation = "GET /api/v1/projects/{project_id}/findings";
export const GATE_DETAIL_OP: Operation = "GET /api/v1/projects/{project_id}/gates/{gate_result_id}";

export type FindingSeverity = "error" | "warning" | "info";
export type FindingStatus = "open" | "fixed" | "listed";

export interface Finding {
  id: string;
  /** `code_review`, `security_review`, `gate:<type>` or `test_integrity`. */
  source: string;
  severity: FindingSeverity;
  confidence: string | null;
  category: string | null;
  file: string | null;
  line: number | null;
  summary: string;
  suggested_fix: string | null;
  task_id: string | null;
  task_key: string | null;
  /** Null when the stored results do not say. */
  status: FindingStatus | null;
  gate_result_id: string | null;
  commit_sha: string | null;
  /** Keys the backend passes through (`quote`, `evidence`, `validated`, `risk`, `excerpt`…). */
  extra?: Record<string, unknown> | null;
}

export interface FindingFilters {
  severity?: string | null;
  source?: string | null;
  taskId?: string | null;
}

export function useFindings(projectId: string, filters: FindingFilters = {}, enabled = true) {
  const available = useEndpoint(FINDINGS_OP);
  const severity = filters.severity ?? null;
  const source = filters.source ?? null;
  const taskId = filters.taskId ?? null;
  const query = useQuery({
    // Under "gates", so the page's live refetch on gate events covers the findings too.
    queryKey: ["project", projectId, "gates", "findings", severity, source, taskId] as const,
    queryFn: ({ signal }) =>
      request<Paged<Finding>>("GET", projectPath(projectId, "/findings"), {
        query: { severity, source, task_id: taskId, limit: 200 },
        signal,
      }),
    enabled: enabled && canTry(available) && projectId !== "",
  });
  return { available, query };
}

export function useGateDetail(projectId: string, gateResultId: string | null) {
  const available = useEndpoint(GATE_DETAIL_OP);
  const query = useQuery({
    queryKey: ["project", projectId, "gate-detail", gateResultId ?? ""] as const,
    queryFn: ({ signal }) =>
      request<GateDetail>("GET", projectPath(projectId, `/gates/${seg(gateResultId ?? "")}`), {
        signal,
      }),
    enabled: canTry(available) && gateResultId !== null && projectId !== "",
    // A stored gate result never changes.
    staleTime: 5 * 60_000,
  });
  return { available, query };
}

export function severityTone(severity: string): { tone: Tone; label: string } {
  switch (severity) {
    case "error":
      return { tone: "fail", label: "Error" };
    case "warning":
      return { tone: "warn", label: "Warning" };
    default:
      return { tone: "idle", label: "Info" };
  }
}

/** Open: still blocking. Listed: recorded, not blocking. Fixed: gone in a later verdict. */
export function findingStatusTone(status: string | null): { tone: Tone; label: string } | null {
  switch (status) {
    case "open":
      return { tone: "fail", label: "Open" };
    case "fixed":
      return { tone: "ok", label: "Fixed" };
    case "listed":
      return { tone: "warn", label: "Listed" };
    default:
      return null;
  }
}

export function sourceLabel(source: string): string {
  if (source === "code_review") return "Code review";
  if (source === "security_review") return "Security review";
  if (source === "test_integrity") return "Weakened check";
  const gate = source.startsWith("gate:") ? source.slice(5) : source;
  return `${gate.replace(/_/g, " ")} gate`;
}

export const SOURCE_FILTERS = [
  { id: "all", label: "Any source" },
  { id: "code_review", label: "Code review" },
  { id: "security_review", label: "Security review" },
  { id: "gate", label: "Gates" },
  { id: "test_integrity", label: "Weakened checks" },
] as const;

export function location(file: string | null, line: number | null): string | null {
  if (!file) return null;
  return line === null ? file : `${file}:${String(line)}`;
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

export interface Blocker {
  key: string;
  severity: string | null;
  summary: string;
  where: string | null;
  excerpt: string | null;
  suggestedFix: string | null;
}

/** The blockers of a stored gate result v2, read defensively: every field is optional. */
export function blockersOf(result: unknown): Blocker[] {
  const list = isRecord(result) && Array.isArray(result.blockers) ? result.blockers : [];
  const blockers: Blocker[] = [];
  list.forEach((item, index) => {
    if (!isRecord(item)) return;
    const summary = text(item.summary);
    if (summary === null) return;
    blockers.push({
      key: `${text(item.id) ?? "blocker"}-${String(index)}`,
      severity: text(item.severity),
      summary,
      where: location(text(item.file), typeof item.line === "number" ? item.line : null),
      excerpt: text(item.excerpt),
      suggestedFix: text(item.suggested_fix),
    });
  });
  return blockers;
}

export interface WideScreen {
  test: string;
  story: string;
  px: number;
}

export interface StoryMetrics {
  /** Failing tests whose screen was not clean (an uncaught error, a 5xx answer). */
  unclean: number;
  failingStories: string[];
  /** Screens wider than a phone, measured on each test's last screen. */
  mobileOverflow: WideScreen[];
}

/** The `e2e_tests` metrics a person acts on; null when the result has none of them. */
export function storyMetrics(result: unknown): StoryMetrics | null {
  const metrics = isRecord(result) && isRecord(result.metrics) ? result.metrics : null;
  if (!metrics) return null;
  const unclean = typeof metrics.unclean === "number" ? metrics.unclean : 0;
  const failingStories = Array.isArray(metrics.failing_stories)
    ? metrics.failing_stories.filter((s): s is string => typeof s === "string")
    : [];
  const mobileOverflow: WideScreen[] = [];
  for (const item of Array.isArray(metrics.mobile_overflow) ? metrics.mobile_overflow : []) {
    if (!isRecord(item) || typeof item.px !== "number") continue;
    mobileOverflow.push({
      test: text(item.test) ?? "",
      story: text(item.story) ?? "",
      px: item.px,
    });
  }
  if (unclean === 0 && failingStories.length === 0 && mobileOverflow.length === 0) return null;
  return { unclean, failingStories, mobileOverflow };
}

export function reasonOf(result: unknown): string | null {
  return isRecord(result) ? text(result.reason) : null;
}

/** The task detail panel of the Task manager, opened on one task. */
export function taskDetailUrl(projectId: string, taskId: string): string {
  return `${projectUrl(projectId, "tasks")}?task=${encodeURIComponent(taskId)}`;
}
