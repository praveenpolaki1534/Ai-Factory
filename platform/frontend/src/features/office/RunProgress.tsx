import {
  CheckCircle2,
  Clock,
  Gauge,
  Hand,
  Hammer,
  type LucideIcon,
  PauseCircle,
  ShieldCheck,
  Wrench,
  XCircle,
} from "lucide-react";

import { useExecution } from "@/features/execution/store";
import {
  countsText,
  liveSignature,
  type RunProgress as Progress,
  timeLeftText,
  useRunProgress,
} from "@/features/execution/progress";
import { cn } from "@/lib/utils";

const STAGES: Record<string, { icon: LucideIcon; className: string; label: string }> = {
  queued: { icon: Clock, className: "border-border", label: "Queued" },
  planning: { icon: Hammer, className: "border-border", label: "Planning" },
  building: { icon: Hammer, className: "border-accent/40", label: "Building" },
  checking: { icon: ShieldCheck, className: "border-accent/40", label: "Checking" },
  fixing: {
    icon: Wrench,
    className: "border-amber-500/50 bg-amber-500/5",
    label: "Fixing by itself",
  },
  readiness: { icon: Gauge, className: "border-accent/40", label: "Readiness review" },
  waiting: { icon: Hand, className: "border-amber-500/50", label: "Waiting for you" },
  paused: { icon: PauseCircle, className: "border-border", label: "Paused" },
  done: { icon: CheckCircle2, className: "border-success/40", label: "Done" },
  failed: { icon: XCircle, className: "border-destructive/40", label: "Stopped" },
  cancelled: { icon: XCircle, className: "border-border", label: "Cancelled" },
};
const UNKNOWN_STAGE = { icon: Clock, className: "border-border", label: "Run" };

/**
 * "What the run is doing": the run's stage in one line (a sprint, a check, a fix round and what
 * fails, the readiness review), its task counts and an estimate of the time left. Nothing renders
 * before the backend serves it or when it cannot be read: the rest of the page still shows the run.
 */
export function RunProgress({ className }: { className?: string | undefined }) {
  const projectId = useExecution((s) => s.projectId);
  const source = useExecution((s) => s.source);
  const run = useExecution((s) => s.run);
  const signature = useExecution((s) => liveSignature(s.run, s.tasks));
  const live = source === "live";
  const { query } = useRunProgress(
    live ? projectId : "",
    live ? (run?.id ?? null) : null,
    signature,
  );
  const progress = query.data;
  if (!live || !run || progress?.run_id !== run.id) return null;
  return <RunProgressCard progress={progress} className={className} />;
}

export function RunProgressCard({
  progress,
  className,
}: {
  progress: Progress;
  className?: string | undefined;
}) {
  const stage = STAGES[progress.stage] ?? UNKNOWN_STAGE;
  const Icon = stage.icon;
  const left = timeLeftText(progress);
  const failing = progress.checkpoint?.failing ?? [];
  return (
    <section
      aria-label="What the run is doing"
      className={cn(
        "rounded-lg border bg-card/95 p-3 text-sm shadow-sm backdrop-blur",
        stage.className,
        className,
      )}
    >
      <div className="flex items-start gap-2.5">
        <Icon
          aria-hidden="true"
          className={cn(
            "mt-0.5 size-5 shrink-0",
            progress.stage === "fixing" ? "text-amber-600 dark:text-amber-400" : "text-accent",
          )}
        />
        <div className="min-w-0 flex-1 space-y-1">
          <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
            {stage.label} · Run #{progress.run_no}
          </p>
          <p aria-live="polite" className="font-semibold break-words">
            {progress.headline}
          </p>
          {progress.detail ? (
            <p className="break-words text-muted-foreground">{progress.detail}</p>
          ) : null}
          {failing.length > 1 ? (
            <ul className="list-disc space-y-0.5 pl-4 text-xs text-muted-foreground">
              {failing.map((line) => (
                <li key={line} className="break-words">
                  {line}
                </li>
              ))}
            </ul>
          ) : null}
          <p className="tabular text-xs text-muted-foreground">
            Tasks: {countsText(progress.tasks)}
            {left ? (
              <span title={progress.time_left?.note}>
                {" · "}
                {left}
              </span>
            ) : null}
          </p>
        </div>
      </div>
    </section>
  );
}
