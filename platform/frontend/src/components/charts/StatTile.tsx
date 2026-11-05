import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

interface StatTileProps {
  /** Sentence case, no trailing colon. Also the region's accessible name. */
  label: string;
  value: ReactNode;
  detail?: ReactNode;
  size?: "lg" | "md";
  className?: string;
}

/** A headline number. Not a chart: when the job is "one figure", show the figure. */
export function StatTile({ label, value, detail, size = "md", className }: StatTileProps) {
  return (
    <section aria-label={label} className={cn("min-w-0", className)}>
      <p className="text-sm text-muted-foreground">{label}</p>
      <p
        className={cn(
          "mt-0.5 font-semibold tracking-tight",
          size === "lg" ? "text-3xl" : "text-2xl",
        )}
      >
        {value}
      </p>
      {detail ? <div className="mt-0.5 text-xs text-muted-foreground">{detail}</div> : null}
    </section>
  );
}
