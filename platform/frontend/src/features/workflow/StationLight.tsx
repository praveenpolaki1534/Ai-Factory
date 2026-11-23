import type { StageStatus } from "@/features/workflow/stages";
import { STATION_STATUS_LABEL } from "@/features/workflow/stations";
import { cn } from "@/lib/utils";

const LOOK: Record<StageStatus, string> = {
  not_planned: "border border-current opacity-40",
  pending: "border-[1.5px] border-current",
  active: "bg-signal shadow-[0_0_0_3px_color-mix(in_srgb,var(--signal)_30%,transparent)]",
  waiting: "border-2 border-warning-fill",
  completed: "bg-success-fill",
  failed: "bg-danger-fill",
};

/**
 * A station's light: sodium while agents work there, green when done, amber when it waits for a
 * person, red when it needs attention. Never colour alone: the label is always available.
 */
export function StationLight({
  status,
  className,
  labelled = true,
}: {
  status: StageStatus;
  className?: string;
  /** Adds the status as screen-reader text; turn off when a visible label says it already. */
  labelled?: boolean;
}) {
  return (
    <span className={cn("relative inline-flex size-2 shrink-0", className)}>
      {status === "active" ? (
        <span
          aria-hidden="true"
          className="absolute inset-0 animate-ping rounded-full bg-signal opacity-60 motion-reduce:hidden"
        />
      ) : null}
      <span aria-hidden="true" className={cn("relative size-2 rounded-full", LOOK[status])} />
      {labelled ? <span className="sr-only">{STATION_STATUS_LABEL[status]}</span> : null}
    </span>
  );
}
