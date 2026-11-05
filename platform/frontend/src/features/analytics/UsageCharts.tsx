/** Usage chart panels shared by project analytics, organization analytics and the dashboard. */
import type { ReactNode } from "react";
import { Link } from "react-router";

import { BarList } from "@/components/charts/BarList";
import { ChartTable } from "@/components/charts/ChartTable";
import { ColumnTrend, type TrendPoint } from "@/components/charts/ColumnTrend";
import { formatUsdTick } from "@/components/charts/scale";
import { SegmentedBar } from "@/components/charts/SegmentedBar";
import { Skeleton } from "@/components/status";
import {
  shortDay,
  totalTokens,
  type UsageGroup,
  type UsageReport,
} from "@/features/analytics/queries";
import { formatCount, formatUsdNumber } from "@/lib/format";
import { formatUsd } from "@/lib/money";

export function Panel({
  title,
  note,
  children,
}: {
  title: string;
  note?: string;
  children: ReactNode;
}) {
  return (
    <section aria-label={title} className="space-y-3 rounded-xl border border-border bg-card p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="font-medium">{title}</h3>
        {note ? <p className="text-xs text-muted-foreground">{note}</p> : null}
      </div>
      {children}
    </section>
  );
}

export function TokenSegments({ totals }: { totals: UsageReport["totals"] }) {
  const segments = [
    { key: "input", label: "Input", value: totals.input_tokens },
    { key: "output", label: "Output", value: totals.output_tokens },
    { key: "cache_read", label: "Cache read", value: totals.cache_read_input_tokens },
    { key: "cache_write", label: "Cache write", value: totals.cache_write_input_tokens },
  ].map((s) => ({ ...s, display: formatCount(s.value) }));
  return (
    <>
      <SegmentedBar label="Tokens by kind" segments={segments} />
      <ChartTable
        caption="Tokens by kind"
        rows={segments}
        rowKey={(r) => r.key}
        columns={[
          { header: "Kind", cell: (r) => r.label },
          { header: "Tokens", cell: (r) => r.value.toLocaleString("en-US"), numeric: true },
        ]}
      />
    </>
  );
}

export function DailyCost({ report }: { report: UsageReport | undefined }) {
  if (!report) return <Skeleton className="h-40" />;
  const days = [...report.groups]
    .filter((g) => g.key)
    .sort((a, b) => (a.key ?? "").localeCompare(b.key ?? ""));
  return <DailyCostChart days={days.map((g) => ({ day: g.key ?? "", cost: g.cost_usd }))} />;
}

/** Shared by project and org pages: `[{day, cost}]` with decimal-string money. */
export function DailyCostChart({ days }: { days: { day: string; cost: string }[] }) {
  if (days.length === 0)
    return <p className="text-sm text-muted-foreground">No spend in this period.</p>;
  const points: TrendPoint[] = days.map((d) => ({
    key: d.day,
    label: shortDay(d.day),
    value: Number(d.cost),
    display: formatUsd(d.cost),
  }));
  const total = points.reduce((sum, p) => sum + p.value, 0);
  const busiest = points.reduce(
    (best, p) => (p.value > best.value ? p : best),
    points[0] ?? { value: 0, label: "", key: "", display: "" },
  );
  const summary = `Daily cost over ${String(points.length)} days, about $${total.toFixed(2)} in total; highest on ${busiest.label} (${busiest.display}).`;
  return (
    <>
      <ColumnTrend points={points} summary={summary} formatTick={formatUsdTick} />
      <ChartTable
        caption="Daily cost"
        rows={points}
        rowKey={(p) => p.key}
        columns={[
          { header: "Day", cell: (p) => p.key },
          { header: "Cost", cell: (p) => p.display, numeric: true },
        ]}
      />
    </>
  );
}

interface GroupBarsProps {
  groups: readonly UsageGroup[];
  label: string;
  name: (group: UsageGroup) => string;
  swatch?: (group: UsageGroup) => string | undefined;
  /** Where a row's name links to (e.g. the project's analytics), or null for no link. */
  link?: (group: UsageGroup) => string | null;
}

export function GroupBars({ groups, label, name, swatch, link }: GroupBarsProps) {
  const rows = groups.map((g, i) => {
    const color = swatch?.(g);
    const href = link?.(g) ?? null;
    return {
      key: g.key ?? `none-${String(i)}`,
      label: name(g),
      detail: `${formatCount(totalTokens(g))} tokens, ${g.calls.toLocaleString("en-US")} calls`,
      value: Number(g.cost_usd),
      display: formatUsd(g.cost_usd),
      ...(color ? { swatch: color } : {}),
      ...(href ? { href } : {}),
    };
  });
  return (
    <>
      <BarList
        rows={rows}
        label={label}
        empty="No calls in this slice."
        formatOther={formatUsdNumber}
        renderLink={(row, children) =>
          row.href ? (
            <Link to={row.href} className="hover:underline">
              {children}
            </Link>
          ) : (
            children
          )
        }
      />
      <ChartTable
        caption={label}
        rows={groups}
        rowKey={(g, i) => g.key ?? `none-${String(i)}`}
        columns={[
          { header: "Name", cell: (g) => name(g) },
          { header: "Calls", cell: (g) => g.calls.toLocaleString("en-US"), numeric: true },
          { header: "Input", cell: (g) => g.input_tokens.toLocaleString("en-US"), numeric: true },
          { header: "Output", cell: (g) => g.output_tokens.toLocaleString("en-US"), numeric: true },
          {
            header: "Cache read",
            cell: (g) => g.cache_read_input_tokens.toLocaleString("en-US"),
            numeric: true,
          },
          { header: "Cost", cell: (g) => formatUsd(g.cost_usd), numeric: true },
        ]}
      />
    </>
  );
}
