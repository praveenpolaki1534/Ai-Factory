/** Usage, cost, budget and dashboard reads (13 §2.4, §2.21). Every figure comes from the ledger. */
import { useQuery } from "@tanstack/react-query";

import { type Availability, canTry, useEndpoint } from "@/api/capabilities";
import type { OrgDashboard } from "@/api/contract";
import { api, ApiProblem, call, type Schemas } from "@/api/http";
import { request, seg } from "@/api/request";

export type ProjectCost = Schemas["ProjectCostOut"];
export type UsageReport = Schemas["UsageReportOut"];
export type UsageGroup = Schemas["UsageGroupOut"];
export type ProjectGroupBy = "model" | "agent_role" | "task" | "tier" | "day";
export type OrgGroupBy = "model" | "agent_role" | "tier" | "day" | "project";

/**
 * These endpoints are in the generated schema, but a backend under parallel development may not
 * serve them yet: every hook reports `available` from the live catalog and only requests when it
 * can (FR-UI-12).
 */
type Served<T> = T & { available: Availability };

function served<T extends object>(query: T, available: Availability): Served<T> {
  return { ...query, available };
}

/** Same key as the top bar's usage chip, so both share one request. */
export function useProjectCost(projectId: string) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/cost");
  const query = useQuery({
    enabled: canTry(available) && projectId !== "",
    queryKey: ["project", projectId, "cost"],
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/cost", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
  });
  return served(query, available);
}

export function useProjectUsage(projectId: string, groupBy: ProjectGroupBy, runId: string | null) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/usage");
  const query = useQuery({
    enabled: canTry(available) && projectId !== "",
    queryKey: ["project", projectId, "usage", groupBy, runId],
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/usage", {
          params: {
            path: { project_id: projectId },
            query: { group_by: groupBy, ...(runId ? { run_id: runId } : {}) },
          },
          signal,
        }),
      ),
    placeholderData: (previous) => previous,
  });
  return served(query, available);
}

export interface DateRange {
  from: string | null;
  to: string | null;
}

export function useOrgUsage(orgId: string, groupBy: OrgGroupBy, range: DateRange) {
  const available = useEndpoint("GET /api/v1/orgs/{org_id}/usage");
  const query = useQuery({
    queryKey: ["org", orgId, "usage", groupBy, range.from, range.to],
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/usage", {
          params: {
            path: { org_id: orgId },
            query: {
              group_by: groupBy,
              ...(range.from ? { from: range.from } : {}),
              ...(range.to ? { to: range.to } : {}),
            },
          },
          signal,
        }),
      ),
    enabled: canTry(available) && orgId !== "",
    placeholderData: (previous) => previous,
  });
  return served(query, available);
}

export function useOrgBudget(orgId: string) {
  const available = useEndpoint("GET /api/v1/orgs/{org_id}/budget");
  const query = useQuery({
    queryKey: ["org", orgId, "budget"],
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/budget", { params: { path: { org_id: orgId } }, signal }),
      ),
    enabled: canTry(available) && orgId !== "",
  });
  return served(query, available);
}

/**
 * `GET /orgs/{org_id}/dashboard` (13 §2.4, spec-only so far). `available` is "missing" when the live
 * OpenAPI document lacks it; a 404 while the catalog is unknown means the same thing.
 */
export function useOrgDashboard(orgId: string) {
  const available = useEndpoint("GET /api/v1/orgs/{org_id}/dashboard");
  const query = useQuery({
    queryKey: ["org", orgId, "dashboard"],
    queryFn: ({ signal }) =>
      request<OrgDashboard>("GET", `/api/v1/orgs/${seg(orgId)}/dashboard`, {
        query: { window: "30d" },
        signal,
      }),
    enabled: canTry(available) && orgId !== "",
    retry: false,
  });
  const notServed =
    available === "missing" || (query.error instanceof ApiProblem && query.error.status === 404);
  return { available, notServed, query };
}

/** ISO dates (YYYY-MM-DD) for "the last n days, including today". */
export function lastDays(days: number, now: Date = new Date()): DateRange {
  const to = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()));
  const from = new Date(to);
  from.setUTCDate(from.getUTCDate() - (days - 1));
  return { from: from.toISOString().slice(0, 10), to: to.toISOString().slice(0, 10) };
}

export function monthToDate(now: Date = new Date()): DateRange {
  const to = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()));
  const from = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 1));
  return { from: from.toISOString().slice(0, 10), to: to.toISOString().slice(0, 10) };
}

export function totalTokens(
  t: Pick<
    UsageGroup,
    "input_tokens" | "output_tokens" | "cache_read_input_tokens" | "cache_write_input_tokens"
  >,
): number {
  return t.input_tokens + t.output_tokens + t.cache_read_input_tokens + t.cache_write_input_tokens;
}

/** "2026-11-03" → "Nov 3" (UTC, as the ledger buckets days). */
export function shortDay(day: string): string {
  const date = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return day;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
}
