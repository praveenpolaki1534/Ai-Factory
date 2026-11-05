import "@/components/charts/charts.css";

import { useState } from "react";

export interface Segment {
  key: string;
  label: string;
  value: number;
  display: string;
}

const SLOTS = ["var(--viz-s1)", "var(--viz-s2)", "var(--viz-s3)", "var(--viz-s4)"] as const;

interface SegmentedBarProps {
  /** At most four parts, in a fixed order: colour follows the part, never its size. */
  segments: readonly Segment[];
  label: string;
}

/** One whole split into parts (e.g. tokens by kind), with a legend that carries every value. */
export function SegmentedBar({ segments, label }: SegmentedBarProps) {
  const [hover, setHover] = useState<string | null>(null);
  const total = segments.reduce((sum, s) => sum + Math.max(0, s.value), 0);
  const pct = (v: number) => (total > 0 ? (v / total) * 100 : 0);
  return (
    <figure className="viz space-y-3">
      <div
        role="img"
        aria-label={`${label}: ${segments.map((s) => `${s.label} ${s.display}`).join(", ")}`}
        className="flex h-3.5 w-full gap-[2px]"
      >
        {total === 0 ? (
          <div className="h-full w-full rounded-[4px] bg-muted" />
        ) : (
          segments.map((s, i) =>
            s.value > 0 ? (
              <div
                key={s.key}
                data-mark
                className="h-full first:rounded-l-[4px] last:rounded-r-[4px] transition-opacity"
                style={{
                  width: `${String(pct(s.value))}%`,
                  minWidth: 3,
                  backgroundColor: SLOTS[i % SLOTS.length],
                  opacity: hover && hover !== s.key ? 0.45 : 1,
                }}
                onPointerEnter={() => {
                  setHover(s.key);
                }}
                onPointerLeave={() => {
                  setHover(null);
                }}
                title={`${s.label}: ${s.display} (${pct(s.value).toFixed(1)}%)`}
              />
            ) : null,
          )
        )}
      </div>
      <figcaption>
        <ul className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-4">
          {segments.map((s, i) => (
            <li
              key={s.key}
              className="min-w-0"
              onPointerEnter={() => {
                setHover(s.key);
              }}
              onPointerLeave={() => {
                setHover(null);
              }}
            >
              <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <span
                  aria-hidden="true"
                  className="size-2.5 shrink-0 rounded-[2px]"
                  style={{ backgroundColor: SLOTS[i % SLOTS.length] }}
                />
                <span className="truncate">{s.label}</span>
              </span>
              <span className="tabular font-semibold">{s.display}</span>
              <span className="tabular ml-1.5 text-xs text-muted-foreground">
                {total > 0 ? `${pct(s.value).toFixed(0)}%` : ""}
              </span>
            </li>
          ))}
        </ul>
      </figcaption>
    </figure>
  );
}
