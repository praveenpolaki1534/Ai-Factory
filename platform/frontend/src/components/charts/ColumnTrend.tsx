import "@/components/charts/charts.css";

import { type KeyboardEvent, useEffect, useRef, useState } from "react";

import { niceTicks } from "@/components/charts/scale";

export interface TrendPoint {
  key: string;
  /** Axis/tooltip label, e.g. "Nov 3". */
  label: string;
  value: number;
  /** Formatted value for labels and the tooltip, e.g. "$4.11". */
  display: string;
}

interface ColumnTrendProps {
  points: readonly TrendPoint[];
  /** One-sentence summary read by screen readers (the chart is role="img"). */
  summary: string;
  formatTick: (value: number) => string;
  height?: number;
}

const PAD = { top: 12, right: 8, bottom: 22, left: 44 };
const MAX_BAR = 24;

function columnPath(x: number, y: number, w: number, h: number): string {
  // 4px rounded data end at the top, square at the baseline.
  const r = Math.min(4, w / 2, h);
  return `M${String(x)},${String(y + h)}V${String(y + r)}Q${String(x)},${String(y)} ${String(x + r)},${String(y)}H${String(x + w - r)}Q${String(x + w)},${String(y)} ${String(x + w)},${String(y + r)}V${String(y + h)}Z`;
}

function useWidth<T extends HTMLElement>(fallback: number) {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width;
      if (w && w > 0) setWidth(Math.round(w));
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
    };
  }, []);
  return { ref, width };
}

/** Single-series column chart over time (daily cost). Hover or arrow keys show each column. */
export function ColumnTrend({ points, summary, formatTick, height = 168 }: ColumnTrendProps) {
  const { ref, width } = useWidth<HTMLDivElement>(600);
  const [active, setActive] = useState<number | null>(null);

  const plotW = Math.max(40, width - PAD.left - PAD.right);
  const plotH = height - PAD.top - PAD.bottom;
  const peak = Math.max(0, ...points.map((p) => p.value));
  const ticks = niceTicks(peak, 3);
  const top = ticks[ticks.length - 1] ?? 1;
  const band = points.length > 0 ? plotW / points.length : plotW;
  const barW = Math.max(2, Math.min(MAX_BAR, band * 0.66));
  const y = (v: number) => PAD.top + plotH - (top > 0 ? (v / top) * plotH : 0);

  const xLabels =
    points.length > 0 ? [0, Math.floor((points.length - 1) / 2), points.length - 1] : [];
  const current = active === null ? null : (points[active] ?? null);

  const onKey = (event: KeyboardEvent<SVGSVGElement>) => {
    if (points.length === 0) return;
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
      const step = event.key === "ArrowRight" ? 1 : -1;
      setActive((i) =>
        i === null
          ? step > 0
            ? 0
            : points.length - 1
          : Math.min(points.length - 1, Math.max(0, i + step)),
      );
    } else if (event.key === "Escape") {
      setActive(null);
    }
  };

  return (
    <div ref={ref} className="viz relative w-full">
      <svg
        role="img"
        aria-label={summary}
        tabIndex={0}
        width={width}
        height={height}
        className="block max-w-full rounded-md outline-none focus-visible:ring-2 focus-visible:ring-ring"
        onKeyDown={onKey}
        onBlur={() => {
          setActive(null);
        }}
        onPointerLeave={() => {
          setActive(null);
        }}
        onPointerMove={(event) => {
          const rect = event.currentTarget.getBoundingClientRect();
          const x = event.clientX - rect.left - PAD.left;
          const i = Math.floor(x / band);
          setActive(i >= 0 && i < points.length ? i : null);
        }}
      >
        {ticks.map((t) => (
          <g key={t}>
            <line
              x1={PAD.left}
              x2={PAD.left + plotW}
              y1={y(t)}
              y2={y(t)}
              stroke={t === 0 ? "var(--viz-axis)" : "var(--viz-grid)"}
              strokeWidth={1}
            />
            <text
              x={PAD.left - 6}
              y={y(t)}
              dy="0.32em"
              textAnchor="end"
              className="tabular fill-muted-foreground text-[10px]"
            >
              {formatTick(t)}
            </text>
          </g>
        ))}
        {points.map((p, i) => {
          const x = PAD.left + i * band + (band - barW) / 2;
          // A column with any value stays visibly taller than an empty one.
          const h = p.value > 0 ? Math.max(3, PAD.top + plotH - y(p.value)) : 0;
          return (
            <g key={p.key}>
              {active === i ? (
                <rect
                  x={PAD.left + i * band}
                  y={PAD.top}
                  width={band}
                  height={plotH}
                  fill="var(--viz-hover)"
                />
              ) : null}
              {h > 0 ? (
                <path
                  data-mark
                  d={columnPath(x, PAD.top + plotH - h, barW, h)}
                  fill="var(--viz-s1)"
                />
              ) : null}
            </g>
          );
        })}
        {xLabels.map((i, n) => {
          const p = points[i];
          if (!p || (n > 0 && xLabels[n - 1] === i)) return null;
          const anchor = n === 0 ? "start" : n === xLabels.length - 1 ? "end" : "middle";
          const x =
            n === 0
              ? PAD.left
              : n === xLabels.length - 1
                ? PAD.left + plotW
                : PAD.left + i * band + band / 2;
          return (
            <text
              key={p.key}
              x={x}
              y={height - 6}
              textAnchor={anchor}
              className="fill-muted-foreground text-[10px]"
            >
              {p.label}
            </text>
          );
        })}
      </svg>
      {current && active !== null ? (
        <div
          role="status"
          className="pointer-events-none absolute top-0 z-10 -translate-x-1/2 rounded-md border border-border bg-card px-2.5 py-1.5 text-xs shadow-md"
          style={{ left: Math.min(width - 50, Math.max(50, PAD.left + active * band + band / 2)) }}
        >
          <p className="tabular font-semibold">{current.display}</p>
          <p className="text-muted-foreground">{current.label}</p>
        </div>
      ) : null}
    </div>
  );
}
