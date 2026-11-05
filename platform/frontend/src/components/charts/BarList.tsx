import "@/components/charts/charts.css";

import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export interface BarRow {
  key: string;
  label: ReactNode;
  /** Secondary text under the label (tokens, calls, tier). Text tokens, never the bar colour. */
  detail?: ReactNode;
  value: number;
  /** Formatted value shown at the bar tip. */
  display: string;
  /** Optional identity chip beside the label (e.g. the robot's accent); not a data colour. */
  swatch?: string;
  href?: string;
}

interface BarListProps {
  rows: readonly BarRow[];
  label: string;
  empty?: ReactNode;
  /** Rows beyond this fold into one "Other" row (no generated colours, no endless lists). */
  limit?: number;
  formatOther?: (value: number) => string;
  renderLink?: (row: BarRow, children: ReactNode) => ReactNode;
}

/**
 * Ranked horizontal bars, one series: bar length = value, value at the tip, sorted descending.
 * Thin (10px) bars with a 4px rounded end, square at the baseline.
 */
export function BarList({ rows, label, empty, limit = 8, formatOther, renderLink }: BarListProps) {
  if (rows.length === 0) {
    return <p className="text-sm text-muted-foreground">{empty ?? "Nothing yet."}</p>;
  }
  const sorted = [...rows].sort((a, b) => b.value - a.value);
  let shown = sorted;
  if (sorted.length > limit && formatOther) {
    const rest = sorted.slice(limit - 1);
    const other = rest.reduce((sum, r) => sum + r.value, 0);
    shown = [
      ...sorted.slice(0, limit - 1),
      {
        key: "__other",
        label: `Other (${String(rest.length)})`,
        value: other,
        display: formatOther(other),
      },
    ];
  }
  const peak = Math.max(0, ...shown.map((r) => r.value));
  return (
    <ul aria-label={label} className="viz space-y-2.5">
      {shown.map((row) => {
        const pct = peak > 0 ? Math.max(row.value > 0 ? 1.5 : 0, (row.value / peak) * 100) : 0;
        const name = (
          <span className="flex min-w-0 items-center gap-2">
            {row.swatch ? (
              <span
                aria-hidden="true"
                className="size-2 shrink-0 rounded-full ring-1 ring-border"
                style={{ backgroundColor: row.swatch }}
              />
            ) : null}
            <span className="truncate">{row.label}</span>
          </span>
        );
        return (
          <li
            key={row.key}
            className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] items-center gap-3 text-sm"
          >
            <div className="min-w-0">
              {row.href && renderLink ? renderLink(row, name) : name}
              {row.detail ? (
                <p className="truncate text-xs text-muted-foreground">{row.detail}</p>
              ) : null}
            </div>
            <div className="flex min-w-0 items-center gap-2">
              <div className="flex-1">
                <div
                  data-mark
                  className={cn(
                    "h-2.5 rounded-r-[4px] bg-[var(--viz-s1)]",
                    row.key === "__other" && "opacity-60",
                  )}
                  style={{ width: `${String(pct)}%` }}
                />
              </div>
              <span className="tabular w-20 shrink-0 text-right font-medium">{row.display}</span>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
