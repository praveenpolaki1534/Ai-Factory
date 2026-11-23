import { linePosition, STATIONS } from "@/features/workflow/stations";
import { cn } from "@/lib/utils";

/**
 * A project's production line in miniature: five segments, filled up to the station it has
 * reached. The station it is at glows with the work light while agents are on it; paused and
 * failed projects show amber and red there instead.
 */
export function LineTrack({
  status,
  className,
  showLabels = false,
}: {
  status: string;
  className?: string;
  showLabels?: boolean;
}) {
  const { at, done } = linePosition(status);
  const here = at >= 0 ? STATIONS[at] : undefined;
  const halted = status === "paused" || status === "failed";
  const summary = done
    ? "Shipped: every station done"
    : here
      ? `At ${here.label}, station ${String(at + 1)} of ${String(STATIONS.length)}`
      : status === "paused"
        ? "Paused: open the project to see where it stopped"
        : status === "failed"
          ? "Stopped with a failure: open the project to see where"
          : "Not on the line yet";
  return (
    <div className={cn("min-w-0", className)} title={summary}>
      <span className="sr-only">{summary}</span>
      <ol aria-hidden="true" className="flex items-center gap-1">
        {STATIONS.map((station, i) => {
          const passed = done || i < at;
          const current = !done && i === at;
          return (
            <li key={station.id} className="min-w-0 flex-1">
              <span
                className={cn(
                  "block h-1.5 rounded-full",
                  passed
                    ? done
                      ? "bg-success-fill"
                      : "bg-foreground/70"
                    : current
                      ? status === "failed"
                        ? "bg-danger-fill"
                        : status === "paused"
                          ? "bg-warning-fill"
                          : "bg-signal"
                      : "bg-muted",
                  current && !halted && "motion-safe:animate-pulse",
                )}
              />
              {showLabels ? (
                <span
                  className={cn(
                    "mt-1.5 block truncate text-[11px]",
                    current ? "font-medium text-foreground" : "text-muted-foreground",
                  )}
                >
                  {station.label}
                </span>
              ) : null}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
