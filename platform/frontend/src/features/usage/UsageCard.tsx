/**
 * What the project's AI calls have cost (13 §2.21, 07 §11.2): tokens, cache effectiveness, failed
 * calls, cost by model and by agent role, and the last 30 days. Every figure comes from the usage
 * ledger; the page never prices tokens itself.
 */
import { useQuery } from "@tanstack/react-query";

import { api, call, type Schemas } from "@/api/http";
import { ProblemAlert, Skeleton } from "@/components/status";
import { Card } from "@/components/ui/field";
import { formatUsd } from "@/lib/money";

type Cost = Schemas["ProjectCostOut"];

const count = new Intl.NumberFormat("en-US");
const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });

const ROLE_LABELS: Record<string, string> = {
  "": "Not attributed",
  orchestrator: "Orchestrator",
  requirements_analyst: "Requirements analyst",
  backend_dev: "Backend developer",
  frontend_dev: "Frontend developer",
  documentation: "Documentation",
};

function roleLabel(role: string): string {
  return ROLE_LABELS[role] ?? role.replaceAll("_", " ");
}

function percent(ratio: number | null): string {
  return ratio === null ? "–" : `${String(Math.round(ratio * 100))}%`;
}

export function UsageCard({ projectId }: { projectId: string }) {
  const cost = useQuery({
    queryKey: ["cost", projectId],
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/cost", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
  });

  if (cost.isPending) return <Skeleton className="h-40" />;
  if (cost.isError) return <ProblemAlert error={cost.error} onRetry={() => void cost.refetch()} />;
  const c = cost.data;
  const totalTokens = c.tokens.input + c.tokens.output + c.tokens.cache_read + c.tokens.cache_write;

  return (
    <Card className="space-y-4">
      <h2 className="text-lg font-semibold">AI usage</h2>
      {totalTokens === 0 && c.failed_requests.calls === 0 ? (
        <p className="text-sm text-muted-foreground">
          No AI calls yet. Usage appears here after the first model call.
        </p>
      ) : (
        <>
          <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
            <Stat label="Input tokens" value={compact.format(c.tokens.input)}>
              {count.format(c.tokens.input)} uncached
            </Stat>
            <Stat label="Output tokens" value={compact.format(c.tokens.output)} />
            <Stat label="Read from cache" value={percent(c.cache.hit_ratio)}>
              saved about {formatUsd(c.cache.estimated_savings_usd)}
            </Stat>
            <Stat label="Failed calls" value={count.format(c.failed_requests.calls)}>
              cost {formatUsd(c.failed_requests.cost_usd)}
            </Stat>
          </dl>
          <Trend points={c.trend} />
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Breakdown
              title="By model"
              rows={c.by_model.map((m) => ({
                key: m.model_config_id ?? m.model,
                label: m.model,
                detail: m.tier.replace(/^t\d_/, ""),
                cost: m.cost_usd,
              }))}
            />
            <Breakdown
              title="By agent role"
              rows={c.by_agent_role.map((r) => ({
                key: r.agent_role || "-",
                label: roleLabel(r.agent_role),
                detail: `${compact.format(r.tokens)} tokens`,
                cost: r.cost_usd,
              }))}
            />
          </div>
        </>
      )}
    </Card>
  );
}

function Stat({
  label,
  value,
  children,
}: {
  label: string;
  value: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="rounded-md border border-border p-3">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="text-xl font-semibold tabular-nums">{value}</dd>
      {children ? <dd className="text-xs text-muted-foreground">{children}</dd> : null}
    </div>
  );
}

function Breakdown({
  title,
  rows,
}: {
  title: string;
  rows: { key: string; label: string; detail: string; cost: string }[];
}) {
  return (
    <section aria-label={title}>
      <h3 className="mb-1 text-sm font-medium">{title}</h3>
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing yet.</p>
      ) : (
        <ul className="divide-y divide-border text-sm">
          {rows.map((row) => (
            <li key={row.key} className="flex items-baseline justify-between gap-2 py-1.5">
              <span className="min-w-0 truncate">
                {row.label} <span className="text-muted-foreground">· {row.detail}</span>
              </span>
              <span className="tabular-nums">{formatUsd(row.cost)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** A day with any spend stays visibly taller than a day with none. */
function barHeight(value: number, peak: number): string {
  if (value <= 0 || peak <= 0) return "2px";
  return `${String(Math.max(10, (value / peak) * 100))}%`;
}

function Trend({ points }: { points: Cost["trend"] }) {
  const values = points.map((p) => Number(p.cost_usd));
  const peak = Math.max(0, ...values);
  const total = points.reduce((sum, p) => sum + Number(p.cost_usd), 0);
  const busiest = points[values.indexOf(peak)];
  const summary =
    peak === 0 || busiest === undefined
      ? `No spend in the last ${String(points.length)} days`
      : `Spend in the last ${String(points.length)} days: about $${total.toFixed(2)}; ` +
        `highest on ${busiest.day} (${formatUsd(busiest.cost_usd)})`;
  return (
    <figure className="space-y-1">
      <div role="img" aria-label={summary} className="flex h-12 items-end gap-px">
        {points.map((p, i) => (
          <div
            key={p.day}
            title={`${p.day}: ${formatUsd(p.cost_usd)}`}
            className="flex-1 rounded-t-sm bg-primary/60"
            style={{ height: barHeight(values[i] ?? 0, peak) }}
          />
        ))}
      </div>
      <figcaption className="text-xs text-muted-foreground">{summary}</figcaption>
    </figure>
  );
}
