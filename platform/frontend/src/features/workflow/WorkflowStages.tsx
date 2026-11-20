import { Fragment } from "react";

import type { PlanEdge } from "@/api/contract";
import { StatusBadge, type Tone } from "@/components/status";
import { RobotAvatar } from "@/features/agents/RobotAvatar";
import { roleInfo } from "@/features/execution/roles";
import { STAGES, type StageStatus } from "@/features/workflow/stages";
import { useStages } from "@/features/workflow/use-stages";
import { formatDuration, secondsBetween } from "@/lib/format";
import { cn } from "@/lib/utils";

const LOOK: Record<StageStatus, { tone: Tone; label: string; bar: string }> = {
  not_planned: { tone: "idle", label: "Not in plan", bar: "bg-border" },
  pending: { tone: "idle", label: "Pending", bar: "bg-muted-foreground/40" },
  active: { tone: "busy", label: "In progress", bar: "bg-accent" },
  waiting: { tone: "warn", label: "Waiting", bar: "bg-warning-fill" },
  completed: { tone: "ok", label: "Done", bar: "bg-success-fill" },
  failed: { tone: "fail", label: "Failed", bar: "bg-danger-fill" },
};

/** Compact horizontal pipeline under the office. */
export function WorkflowStrip({ edges }: { edges: readonly PlanEdge[] }) {
  const stages = useStages(edges);
  return (
    <ol aria-label="Delivery stages" className="flex min-w-max items-stretch gap-0 px-3 py-2">
      {stages.map((stage, i) => {
        const next = stages[i + 1];
        const look = LOOK[stage.status];
        return (
          <Fragment key={stage.def.id}>
            <li
              className={cn(
                "flex w-36 shrink-0 flex-col gap-1 rounded-md border px-2.5 py-2",
                stage.status === "active"
                  ? "border-accent/60 bg-accent-soft/60"
                  : "border-border bg-card",
                stage.status === "not_planned" && "opacity-60",
              )}
              title={`${stage.def.name}: ${stage.note ?? look.label}${stage.detail ? ` (${stage.detail})` : ""}`}
            >
              <div className="flex items-center gap-1.5">
                <span className="tabular text-[11px] text-muted-foreground">{i + 1}</span>
                <span className="truncate text-xs font-medium">{stage.def.name}</span>
              </div>
              <div className="flex items-center gap-1.5">
                <RobotAvatar role={stage.roles[0] ?? stage.def.lead} size={18} />
                <span className="truncate text-[11px] text-muted-foreground">
                  {stage.note ?? look.label}
                </span>
              </div>
              <Progress value={stage.progress} className={look.bar} />
            </li>
            {next ? (
              <Connector
                active={stage.status === "completed" && next.status === "active"}
                done={stage.status === "completed"}
              />
            ) : null}
          </Fragment>
        );
      })}
    </ol>
  );
}

function Connector({ active, done }: { active: boolean; done: boolean }) {
  return (
    <li aria-hidden="true" className="flex w-5 shrink-0 items-center">
      <svg viewBox="0 0 20 4" className="w-full overflow-visible">
        <line
          x1="0"
          y1="2"
          x2="20"
          y2="2"
          strokeWidth="2"
          className={cn(
            active ? "flow-dash stroke-accent" : done ? "stroke-success-fill" : "stroke-border",
          )}
        />
      </svg>
    </li>
  );
}

function Progress({ value, className }: { value: number | null; className: string }) {
  const pct = value === null ? 0 : Math.round(value * 100);
  return (
    <div
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={value === null ? undefined : pct}
      aria-label="Stage progress"
      className="h-1 overflow-hidden rounded-full bg-muted"
    >
      <div
        className={cn("h-full rounded-full transition-[width] duration-500", className)}
        style={{ width: `${String(pct)}%` }}
      />
    </div>
  );
}

/** Full stage board for the Task Manager: responsible agents, progress, duration, deps, outputs. */
export function WorkflowBoard({ edges }: { edges: readonly PlanEdge[] }) {
  const stages = useStages(edges);
  const names = new Map(STAGES.map((s) => [s.id, s.name]));
  return (
    <ol
      aria-label="Delivery stages"
      className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3"
    >
      {stages.map((stage, i) => {
        const look = LOOK[stage.status];
        const duration = stage.startedAt
          ? formatDuration(secondsBetween(stage.startedAt, stage.completedAt))
          : "–";
        return (
          <li
            key={stage.def.id}
            className={cn(
              "flex flex-col gap-3 rounded-lg border bg-card p-4",
              stage.status === "active" ? "border-accent/60" : "border-border",
            )}
          >
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-baseline gap-2">
                <span className="tabular text-sm text-muted-foreground">{i + 1}</span>
                <h3 className="font-medium">{stage.def.name}</h3>
              </div>
              <StatusBadge tone={look.tone} label={stage.note ?? look.label} />
            </div>
            <div className="flex items-center gap-2">
              <Progress value={stage.progress} className={look.bar} />
              <span className="tabular w-16 shrink-0 text-right text-xs text-muted-foreground">
                {stage.total > 0 ? `${String(stage.completed)}/${String(stage.total)} tasks` : "–"}
              </span>
            </div>
            {stage.detail ? <p className="text-xs text-muted-foreground">{stage.detail}</p> : null}
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-sm">
              <dt className="text-muted-foreground">Agents</dt>
              <dd className="flex flex-wrap gap-1.5">
                {(stage.roles.length > 0 ? stage.roles : [stage.def.lead]).map((role) => (
                  <span key={role} className="inline-flex items-center gap-1">
                    <RobotAvatar role={role} size={18} />
                    <span className={cn(stage.roles.length === 0 && "text-muted-foreground")}>
                      {roleInfo(role).name}
                    </span>
                  </span>
                ))}
              </dd>
              <dt className="text-muted-foreground">Duration</dt>
              <dd className="tabular">{duration}</dd>
              <dt className="text-muted-foreground">Depends on</dt>
              <dd>
                {stage.dependsOn.length > 0
                  ? stage.dependsOn.map((d) => names.get(d)).join(", ")
                  : "–"}
              </dd>
              <dt className="text-muted-foreground">Outputs</dt>
              <dd className="min-w-0">
                {stage.outputs.length > 0 ? (
                  <ul className="space-y-0.5">
                    {stage.outputs.slice(0, 4).map((path) => (
                      <li key={path} className="truncate font-mono text-xs" title={path}>
                        {path}
                      </li>
                    ))}
                    {stage.outputs.length > 4 ? (
                      <li className="text-xs text-muted-foreground">
                        and {stage.outputs.length - 4} more
                      </li>
                    ) : null}
                  </ul>
                ) : (
                  "–"
                )}
              </dd>
            </dl>
          </li>
        );
      })}
    </ol>
  );
}
