/**
 * Token & cost analytics for one project (02 §8.7, 13 §2.21). The project-to-date summary comes from
 * `GET /cost`; the breakdowns below the run filter come from `GET /usage` grouped by day, model,
 * agent role and tier, so every chart under the filter shows the same slice.
 */
import { useState } from "react";
import { Link, useParams } from "react-router";

import { projectUrl } from "@/app/shell/current-project";
import { Meter } from "@/components/charts/Meter";
import { StatTile } from "@/components/charts/StatTile";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton } from "@/components/status";
import { Select } from "@/components/ui/field";
import {
  type ProjectCost,
  totalTokens,
  useProjectCost,
  useProjectUsage,
} from "@/features/analytics/queries";
import { usePlainRunOptions } from "@/features/analytics/runs";
import { DailyCost, GroupBars, Panel, TokenSegments } from "@/features/analytics/UsageCharts";
import { humanize, roleInfo, tierLabel } from "@/features/execution/roles";
import { formatCount, percent } from "@/lib/format";
import { formatUsd } from "@/lib/money";

export function ProjectAnalyticsPage() {
  const { projectId = "" } = useParams();
  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-6xl space-y-8 px-4 py-6 md:px-8">
        <header>
          <h1 className="text-2xl font-semibold md:text-[1.75rem]">Token &amp; cost analytics</h1>
          <p className="text-sm text-muted-foreground">
            What this project&apos;s agents have spent, from the usage ledger. Nothing here is
            estimated by the browser.
          </p>
        </header>
        <ProjectToDate projectId={projectId} />
        <Breakdowns projectId={projectId} />
      </div>
    </div>
  );
}

function ProjectToDate({ projectId }: { projectId: string }) {
  const cost = useProjectCost(projectId);
  if (cost.available === "missing") {
    return (
      <WaitingOnBackend
        operation="GET /api/v1/projects/{project_id}/cost"
        feature="Project spend and tokens"
        phase="P2"
      />
    );
  }
  if (cost.isPending) return <Skeleton className="h-28" />;
  if (cost.isError) return <ProblemAlert error={cost.error} onRetry={() => void cost.refetch()} />;
  const c = cost.data;
  const tokens = c.tokens.input + c.tokens.output + c.tokens.cache_read + c.tokens.cache_write;
  return (
    <section aria-labelledby="to-date" className="space-y-4">
      <h2 id="to-date" className="sr-only">
        Project to date
      </h2>
      <div className="grid grid-cols-1 gap-x-8 gap-y-5 rounded-xl border border-border bg-card p-5 sm:grid-cols-2 lg:grid-cols-[repeat(4,minmax(0,1fr))_minmax(0,1.4fr)]">
        <StatTile
          size="lg"
          label="Spent"
          value={formatUsd(c.spent_usd)}
          detail={`${formatUsd(c.reserved_usd)} reserved for running calls`}
        />
        <StatTile
          label="Total tokens"
          value={formatCount(tokens)}
          detail={`${formatCount(c.tokens.output)} output`}
        />
        <StatTile
          label="Read from cache"
          value={percent(c.cache.hit_ratio)}
          detail={`Saved about ${formatUsd(c.cache.estimated_savings_usd)}`}
        />
        <StatTile
          label="Failed calls"
          value={c.failed_requests.calls.toLocaleString("en-US")}
          detail={`Cost ${formatUsd(c.failed_requests.cost_usd)}`}
        />
        <BudgetSummary projectId={projectId} cost={c} />
      </div>
    </section>
  );
}

function BudgetSummary({ projectId, cost }: { projectId: string; cost: ProjectCost }) {
  const { budget } = cost;
  const link = (
    <Link to={projectUrl(projectId)} className="text-accent hover:underline">
      Change on the project overview
    </Link>
  );
  if (budget.limit_usd === null) {
    return (
      <div className="text-sm">
        <p className="text-muted-foreground">Budget</p>
        <p className="mt-0.5 font-medium">No limit set</p>
        <p className="mt-0.5 text-xs">{link}</p>
      </div>
    );
  }
  const limit = Number(budget.limit_usd);
  const used = limit > 0 ? Number(cost.spent_usd) / limit : 1;
  return (
    <Meter
      label="Budget used"
      value={used}
      valueText={`${formatUsd(cost.spent_usd)} of ${formatUsd(budget.limit_usd)}`}
      thresholds={{ warn: budget.warn_threshold_pct / 100 }}
      detail={
        <>
          {formatUsd(budget.remaining_usd)} left, policy {humanize(budget.policy).toLowerCase()}.{" "}
          {link}
        </>
      }
    />
  );
}

function Breakdowns({ projectId }: { projectId: string }) {
  const [runId, setRunId] = useState<string | null>(null);
  const runs = usePlainRunOptions(projectId);
  const byDay = useProjectUsage(projectId, "day", runId);
  const byModel = useProjectUsage(projectId, "model", runId);
  const byRole = useProjectUsage(projectId, "agent_role", runId);
  const byTier = useProjectUsage(projectId, "tier", runId);
  const refetching =
    byDay.isFetching || byModel.isFetching || byRole.isFetching || byTier.isFetching;
  const totals = byModel.data?.totals;
  const runLabel =
    runId === null ? "all runs" : (runs.options.find((r) => r.id === runId)?.label ?? "this run");
  if (byModel.available === "missing") {
    return (
      <WaitingOnBackend
        compact
        operation="GET /api/v1/projects/{project_id}/usage"
        feature="Usage breakdowns by model, agent and day"
        phase="P2"
      />
    );
  }

  return (
    <section aria-labelledby="breakdown" className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h2 id="breakdown" className="text-lg font-semibold">
          Breakdown for {runLabel}
        </h2>
        <label className="flex items-center gap-2 text-sm">
          <span className="text-muted-foreground">Run</span>
          <Select
            className="w-auto"
            value={runId ?? ""}
            onChange={(e) => {
              setRunId(e.target.value === "" ? null : e.target.value);
            }}
          >
            <option value="">All runs</option>
            {runs.options.map((r) => (
              <option key={r.id} value={r.id}>
                {r.label}
              </option>
            ))}
          </Select>
        </label>
      </div>

      {byModel.isError ? (
        <ProblemAlert error={byModel.error} onRetry={() => void byModel.refetch()} />
      ) : null}
      {byModel.isPending ? (
        <Skeleton className="h-64" />
      ) : totals ? (
        <div
          className={
            refetching ? "space-y-5 opacity-60 transition-opacity" : "space-y-5 transition-opacity"
          }
        >
          {totals.calls === 0 ? (
            <p className="rounded-lg border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
              No AI calls for {runLabel} yet. Charts fill in after the first model call.
            </p>
          ) : (
            <>
              <Panel
                title="Tokens by kind"
                note={`${formatCount(totalTokens(totals))} tokens in ${totals.calls.toLocaleString("en-US")} calls`}
              >
                <TokenSegments totals={totals} />
              </Panel>
              <Panel
                title="Daily cost"
                note={runId === null ? "Days with AI calls" : "Days this run made AI calls"}
              >
                <DailyCost report={byDay.data} />
              </Panel>
              <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
                <Panel
                  title="Cost per agent"
                  note="Calls without a role are platform utility calls"
                >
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
              </div>
              <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
                <Panel title="Cache effectiveness">
                  <Meter
                    label="Input read from cache"
                    value={totals.cache_hit_ratio}
                    valueText={percent(totals.cache_hit_ratio)}
                    detail={`${formatCount(totals.cache_read_input_tokens)} cached of ${formatCount(totals.cache_read_input_tokens + totals.input_tokens)} input tokens`}
                  />
                  <p className="mt-4 text-sm text-muted-foreground">
                    {totals.failed_calls.toLocaleString("en-US")} failed calls cost{" "}
                    {formatUsd(totals.failed_cost_usd)}.
                  </p>
                </Panel>
                <Panel title="Cost by model tier">
                  <GroupBars
                    groups={byTier.data?.groups ?? []}
                    label="Cost by model tier"
                    name={(g) => tierLabel(g.key)}
                  />
                </Panel>
              </div>
            </>
          )}
        </div>
      ) : null}
    </section>
  );
}
