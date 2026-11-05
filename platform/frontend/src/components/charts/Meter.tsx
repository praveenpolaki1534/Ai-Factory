import "@/components/charts/charts.css";

import { AlertTriangle, CheckCircle2, XCircle } from "lucide-react";
import type { ReactNode } from "react";

interface MeterProps {
  label: string;
  /** 0–1 share (cache hit ratio, budget used). Null shows an empty track. */
  value: number | null;
  valueText: string;
  detail?: ReactNode;
  /**
   * Budget mode: fill severity follows thresholds (accent → warning → critical) and the state is
   * spelled out with an icon and text, never colour alone. Without it the meter is neutral.
   */
  thresholds?: { warn: number };
}

export function Meter({ label, value, valueText, detail, thresholds }: MeterProps) {
  const share = value === null ? 0 : Math.min(1, Math.max(0, value));
  let fill = "var(--viz-s1)";
  let state: { icon: typeof CheckCircle2; text: string; className: string } | null = null;
  if (thresholds && value !== null) {
    if (value >= 1) {
      fill = "var(--viz-critical)";
      state = { icon: XCircle, text: "Limit reached", className: "text-destructive" };
    } else if (value >= thresholds.warn) {
      fill = "var(--viz-warn)";
      state = {
        icon: AlertTriangle,
        text: "Past the warning threshold",
        className: "text-warning",
      };
    } else {
      state = { icon: CheckCircle2, text: "Within budget", className: "text-success" };
    }
  }
  const Icon = state?.icon;
  return (
    <div className="viz space-y-1.5">
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <span className="text-muted-foreground">{label}</span>
        <span className="tabular font-semibold">{valueText}</span>
      </div>
      <div
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={value === null ? undefined : Math.round(share * 100)}
        aria-valuetext={valueText}
        className="relative h-2 w-full overflow-hidden rounded-full bg-[var(--viz-track)]"
      >
        <div
          data-mark
          className="h-full rounded-full transition-[width]"
          style={{ width: `${String(share * 100)}%`, backgroundColor: fill }}
        />
        {thresholds ? (
          <span
            aria-hidden="true"
            className="absolute top-0 h-full w-0.5 bg-card"
            style={{ left: `${String(thresholds.warn * 100)}%` }}
          />
        ) : null}
      </div>
      {state && Icon ? (
        <p className={`flex items-center gap-1 text-xs ${state.className}`}>
          <Icon aria-hidden="true" className="size-3.5" /> {state.text}
        </p>
      ) : null}
      {detail ? <div className="text-xs text-muted-foreground">{detail}</div> : null}
    </div>
  );
}
