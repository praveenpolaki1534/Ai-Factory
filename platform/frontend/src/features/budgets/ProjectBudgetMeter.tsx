import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { canTry, useEndpoint } from "@/api/capabilities";
import { api, call } from "@/api/http";
import { projectUrl } from "@/app/shell/current-project";
import { useRefreshOn } from "@/features/execution/revisions";
import { formatUsd, percentOf } from "@/lib/money";
import { cn } from "@/lib/utils";

/**
 * Header budget meter (02 §8.3): the project's spend against its limit. Shares its cache with the
 * project page's budget card and refreshes on `budget.*` events and while a run spends.
 */
export function ProjectBudgetMeter({ projectId, live }: { projectId: string; live: boolean }) {
  const served = useEndpoint("GET /api/v1/projects/{project_id}/budget");
  useRefreshOn("budget", ["budget", projectId]);
  const budget = useQuery({
    // Same key as BudgetCard on the project page.
    queryKey: ["budget", projectId],
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/budget", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: canTry(served) && projectId !== "",
    refetchInterval: live ? 30_000 : false,
  });
  const b = budget.data;
  const limit = b?.limit_usd ?? null;
  if (!b || limit === null) return null;
  const used = percentOf(b.spent_usd, limit) ?? 0;
  const tone = b.exhausted_at
    ? "bg-danger-fill"
    : used >= b.warn_threshold_pct
      ? "bg-warning-fill"
      : "bg-accent";
  const label = `AI budget: ${formatUsd(b.spent_usd)} of ${formatUsd(limit)} used${b.exhausted_at ? ", used up" : ""}`;
  return (
    <Link
      to={projectUrl(projectId)}
      title={label}
      aria-label={label}
      className="hidden items-center gap-2 rounded-md px-2 py-1 text-xs hover:bg-muted lg:flex pointer-coarse:py-2.5"
    >
      <span className="text-muted-foreground">Budget</span>
      <span
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={used}
        aria-label="Budget used"
        className="h-1.5 w-16 overflow-hidden rounded-full bg-muted"
      >
        <span
          className={cn("block h-full rounded-full", tone)}
          style={{ width: `${String(used)}%` }}
        />
      </span>
      <span className={cn("tabular font-medium", b.exhausted_at && "text-destructive")}>
        {used}%
      </span>
    </Link>
  );
}
