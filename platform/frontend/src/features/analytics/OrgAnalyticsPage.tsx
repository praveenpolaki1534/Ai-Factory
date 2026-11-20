/**
 * Organization analytics (02 §8.7, 13 §2.21): spend and tokens across the projects you can see,
 * from `GET /orgs/{org_id}/usage`, with the org budget and the run/agent summary from
 * `GET /orgs/{org_id}/dashboard` when the API serves it.
 */
import { Check } from "lucide-react";
import { useState } from "react";

import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { Meter } from "@/components/charts/Meter";
import { StatTile } from "@/components/charts/StatTile";
import { EmptyState, ProblemAlert, Skeleton } from "@/components/status";
import {
  type DateRange,
  lastDays,
  monthToDate,
  totalTokens,
  useOrgBudget,
  useOrgDashboard,
  useOrgUsage,
} from "@/features/analytics/queries";
import { DailyCostChart, GroupBars, Panel, TokenSegments } from "@/features/analytics/UsageCharts";
import { roleInfo, tierLabel } from "@/features/execution/roles";
import { useSession } from "@/features/session/org-context";
import { formatCount, percent } from "@/lib/format";
import { formatUsd } from "@/lib/money";
import { cn } from "@/lib/utils";

const PRESETS = [
  { id: "7d", label: "Last 7 days", range: () => lastDays(7) },
  { id: "30d", label: "Last 30 days", range: () => lastDays(30) },
  { id: "90d", label: "Last 90 days", range: () => lastDays(90) },
  { id: "mtd", label: "Month to date", range: () => monthToDate() },
] as const;

type PresetId = (typeof PRESETS)[number]["id"];

export function OrgAnalyticsPage() {
  const { org } = useSession();
  const [preset, setPreset] = useState<PresetId>("30d");
  if (!org) return <EmptyState title="No organization selected" />;
  const range = (PRESETS.find((p) => p.id === preset) ?? PRESETS[1]).range();
  return (
    <div className="mx-auto max-w-6xl space-y-8">
      <header className="space-y-1">
        <h1 className="text-2xl font-bold tracking-tight">Organization analytics</h1>
        <p className="text-sm text-muted-foreground">
          AI spend and tokens for {org.name}, across the projects you can see.
        </p>
      </header>
      <OrgSummary orgId={org.id} />
      <section aria-labelledby="org-breakdown" className="space-y-5">
        <div className="flex flex-wrap items-center gap-3">
          <h2 id="org-breakdown" className="mr-auto text-lg font-semibold">
            Usage
          </h2>
          <div
            role="radiogroup"
            aria-label="Date range"
            className="flex flex-wrap gap-1 rounded-lg border border-border bg-card p-1"
          >
            {PRESETS.map((p) => (
              <button
                key={p.id}
                type="button"
                role="radio"
                aria-checked={preset === p.id}
                onClick={() => {
                  setPreset(p.id);
                }}
                className={cn(
                  "inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-sm hover:bg-muted max-sm:py-2 pointer-coarse:py-2",
                  preset === p.id && "bg-muted font-medium",
                )}
              >
                {preset === p.id ? <Check aria-hidden="true" className="size-4" /> : null}
                {p.label}
              </button>
            ))}
          </div>
        </div>
        <OrgBreakdowns orgId={org.id} range={range} />
      </section>
    </div>
  );
}

function OrgSummary({ orgId }: { orgId: string }) {
  const budget = useOrgBudget(orgId);
  const dashboard = useOrgDashboard(orgId);
  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
      <section aria-label="Runs and agents" className="rounded-xl border border-border bg-card p-5">
        <h2 className="mb-4 font-medium">Runs and agents, last 30 days</h2>
        {dashboard.notServed ? (
          <WaitingOnBackend
            compact
            operation="GET /api/v1/orgs/{org_id}/dashboard"
            feature="The run and agent summary"
            phase="P4"
          />
        ) : dashboard.query.isPending ? (
          <Skeleton className="h-16" />
        ) : dashboard.query.isError ? (
          <ProblemAlert
            error={dashboard.query.error}
            onRetry={() => void dashboard.query.refetch()}
          />
        ) : (
          <div className="grid grid-cols-2 gap-5 sm:grid-cols-4">
            <StatTile
              label="Running agents"
              value={dashboard.query.data.agents.running.toLocaleString("en-US")}
            />
            <StatTile
              label="Failed tasks"
              value={dashboard.query.data.executions.failed.toLocaleString("en-US")}
            />
            <StatTile
              label="Run success rate"
              value={percent(dashboard.query.data.success_rate.value)}
              detail={dashboard.query.data.success_rate.definition}
            />
            <StatTile
              label="Month to date"
              // Null without org:view_costs.
              value={
                dashboard.query.data.cost
                  ? formatUsd(dashboard.query.data.cost.month_to_date_usd)
                  : "–"
              }
            />
          </div>
        )}
      </section>
      <section
        aria-label="Organization budget"
        className="rounded-xl border border-border bg-card p-5"
      >
        <h2 className="mb-4 font-medium">Organization budget</h2>
        {budget.available === "missing" ? (
          <WaitingOnBackend
            compact
            operation="GET /api/v1/orgs/{org_id}/budget"
            feature="The organization budget"
            phase="P2"
          />
        ) : budget.isPending ? (
          <Skeleton className="h-16" />
        ) : budget.isError ? (
          <ProblemAlert error={budget.error} onRetry={() => void budget.refetch()} />
        ) : budget.data.limit_usd === null ? (
          <p className="text-sm text-muted-foreground">
            No limit set. {formatUsd(budget.data.spent_usd)} spent this{" "}
            {budget.data.period === "monthly" ? "month" : "period"}.
          </p>
        ) : (
          <Meter
            label={budget.data.period === "monthly" ? "Used this month" : "Used"}
            value={
              Number(budget.data.limit_usd) > 0
                ? Number(budget.data.spent_usd) / Number(budget.data.limit_usd)
                : 1
            }
            valueText={`${formatUsd(budget.data.spent_usd)} of ${formatUsd(budget.data.limit_usd)}`}
            thresholds={{ warn: budget.data.warn_threshold_pct / 100 }}
            detail={`${formatUsd(budget.data.remaining_usd)} left`}
          />
        )}
      </section>
    </div>
  );
}

function OrgBreakdowns({ orgId, range }: { orgId: string; range: DateRange }) {
  const byProject = useOrgUsage(orgId, "project", range);
  const byDay = useOrgUsage(orgId, "day", range);
  const byRole = useOrgUsage(orgId, "agent_role", range);
  const byModel = useOrgUsage(orgId, "model", range);
  const byTier = useOrgUsage(orgId, "tier", range);
  if (byProject.available === "missing") {
    return (
      <WaitingOnBackend
        operation="GET /api/v1/orgs/{org_id}/usage"
        feature="Organization usage and cost"
        phase="P2"
      />
    );
  }
  if (byProject.isPending) return <Skeleton className="h-64" />;
  if (byProject.isError)
    return <ProblemAlert error={byProject.error} onRetry={() => void byProject.refetch()} />;
  const totals = byProject.data.totals;
  const refetching = [byProject, byDay, byRole, byModel, byTier].some((q) => q.isFetching);
  if (totals.calls === 0) {
    return (
      <p className="rounded-lg border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
        No AI calls in this period. Start a factory run in any project to see spend here.
      </p>
    );
  }
  const days = [...(byDay.data?.groups ?? [])]
    .filter((g) => g.key)
    .sort((a, b) => (a.key ?? "").localeCompare(b.key ?? ""))
    .map((g) => ({ day: g.key ?? "", cost: g.cost_usd }));
  return (
    <div className={cn("space-y-5 transition-opacity", refetching && "opacity-60")}>
      <div className="grid grid-cols-2 gap-5 rounded-xl border border-border bg-card p-5 sm:grid-cols-4">
        <StatTile size="lg" label="Cost" value={formatUsd(totals.cost_usd)} />
        <StatTile
          label="Tokens"
          value={formatCount(totalTokens(totals))}
          detail={`${totals.calls.toLocaleString("en-US")} calls`}
        />
        <StatTile
          label="Cached tokens"
          value={formatCount(totals.cache_read_input_tokens)}
          detail={`${percent(totals.cache_hit_ratio)} of input`}
        />
        <StatTile
          label="Failed calls"
          value={totals.failed_calls.toLocaleString("en-US")}
          detail={`Cost ${formatUsd(totals.failed_cost_usd)}`}
        />
      </div>
      <Panel title="Daily cost">
        <DailyCostChart days={days} />
      </Panel>
      <Panel title="Tokens by kind">
        <TokenSegments totals={totals} />
      </Panel>
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Panel title="Cost by project">
          <GroupBars
            groups={byProject.data.groups}
            label="Cost by project"
            name={(g) => g.label ?? g.key ?? "Unknown project"}
            link={(g) => (g.key ? projectUrl(g.key, "usage") : null)}
          />
        </Panel>
        <Panel title="Cost per agent">
          <GroupBars
            groups={byRole.data?.groups ?? []}
            label="Cost per agent"
            name={(g) => (g.key ? roleInfo(g.key).name : "Platform utility calls")}
            swatch={(g) => (g.key ? roleInfo(g.key).accent : undefined)}
          />
        </Panel>
        <Panel title="Cost by model">
          <GroupBars
            groups={byModel.data?.groups ?? []}
            label="Cost by model"
            name={(g) => g.label ?? g.key ?? "Unknown model"}
          />
        </Panel>
        <Panel title="Cost by model tier">
          <GroupBars
            groups={byTier.data?.groups ?? []}
            label="Cost by model tier"
            name={(g) => tierLabel(g.key)}
          />
        </Panel>
      </div>
    </div>
  );
}
