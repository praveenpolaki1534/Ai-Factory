import { memo, useMemo } from "react";
import { useShallow } from "zustand/react/shallow";

import { StatusBadge } from "@/components/status";
import { RobotAvatar } from "@/features/agents/RobotAvatar";
import type { RobotState } from "@/features/execution/model";
import { departmentName, type DepartmentId, roleInfo, ROLES } from "@/features/execution/roles";
import { useAgent, useExecution } from "@/features/execution/store";
import { useOfficeUi } from "@/features/office/office-ui";
import { isActiveState, STATE_LOOK } from "@/features/office/robot-state";
import { formatCount, formatUsdNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

export type RosterFilter = "all" | "active" | "attention" | "done" | "idle";

function matchesFilter(state: RobotState, filter: RosterFilter): boolean {
  switch (filter) {
    case "all":
      return true;
    case "active":
      return isActiveState(state);
    case "attention":
      return state === "failed" || state === "waiting";
    case "done":
      return state === "completed";
    case "idle":
      return state === "idle";
    default:
      return true;
  }
}

interface Props {
  compact?: boolean;
  department?: DepartmentId | "all";
  filter?: RosterFilter;
}

/** Every agent as a card, in roster order; click to inspect. */
export function AgentRoster({ compact = false, department = "all", filter = "all" }: Props) {
  const states = useExecution(
    useShallow((s) => Object.fromEntries(Object.values(s.agents).map((a) => [a.role, a.robot]))),
  );
  const order = useMemo(() => {
    const known: string[] = ROLES.map((r) => r.role);
    const extra = Object.keys(states).filter((r) => !known.includes(r));
    return [...known, ...extra].filter((role) => role in states);
  }, [states]);
  const visible = order.filter((role) => {
    const state = states[role] ?? "idle";
    return (
      (department === "all" || roleInfo(role).department === department) &&
      matchesFilter(state, filter)
    );
  });
  if (visible.length === 0) {
    return (
      <p className="rounded-lg border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
        No agents match these filters.
      </p>
    );
  }
  return (
    <ul
      className={cn(
        "grid gap-3",
        compact ? "grid-cols-1 sm:grid-cols-2" : "sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4",
      )}
    >
      {visible.map((role) => (
        <li key={role}>
          <AgentCard role={role} compact={compact} />
        </li>
      ))}
    </ul>
  );
}

const AgentCard = memo(function AgentCard({ role, compact }: { role: string; compact: boolean }) {
  const view = useAgent(role);
  const task = useExecution((s) => (view?.taskId ? (s.tasks[view.taskId] ?? null) : null));
  const usage = useExecution((s) => s.roleUsage[role]);
  const selected = useOfficeUi((s) => s.selectedRole === role);
  const select = useOfficeUi((s) => s.select);
  if (!view) return null;
  const info = roleInfo(role);
  const look = STATE_LOOK[view.robot];
  const pct = view.progress === null ? null : Math.round(view.progress * 100);
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={() => {
        select(selected ? null : role);
      }}
      className={cn(
        "flex w-full flex-col gap-3 rounded-lg border bg-card p-3 text-left transition-colors hover:border-accent/60",
        selected ? "border-accent ring-2 ring-accent/30" : "border-border",
      )}
    >
      <div className="flex items-start gap-3">
        <RobotAvatar role={role} state={view.robot} size={compact ? 36 : 44} />
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium">{info.name}</p>
          <p className="text-xs text-muted-foreground">{departmentName(info.department)}</p>
        </div>
        <StatusBadge tone={look.tone === "busy" ? "ok" : look.tone} label={view.label} />
      </div>
      <p className={cn("line-clamp-2 min-h-10 text-sm", task ? "" : "text-muted-foreground")}>
        {task?.title ?? (view.totals.total > 0 ? "No open task" : "Not in this run")}
      </p>
      {view.activity && view.activity !== task?.title && !compact ? (
        <p className="truncate font-mono text-xs text-muted-foreground" title={view.activity}>
          {view.activity}
        </p>
      ) : null}
      <div className="flex items-center gap-2">
        <div
          role="progressbar"
          aria-label={`${info.name} progress`}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct ?? undefined}
          className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted"
        >
          <div
            className="h-full rounded-full"
            style={{ width: `${String(pct ?? 0)}%`, backgroundColor: info.accent }}
          />
        </div>
        <span className="tabular text-xs text-muted-foreground">
          {view.totals.total > 0
            ? `${String(view.totals.completed)}/${String(view.totals.total)}`
            : "–"}
        </span>
      </div>
      {!compact ? (
        <dl className="flex justify-between text-xs">
          <div>
            <dt className="text-muted-foreground">Tokens</dt>
            <dd className="tabular font-medium">
              {usage
                ? formatCount(usage.input + usage.output + usage.cacheRead + usage.cacheWrite)
                : "–"}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Cached</dt>
            <dd className="tabular font-medium">{usage ? formatCount(usage.cacheRead) : "–"}</dd>
          </div>
          <div className="text-right">
            <dt className="text-muted-foreground">Cost</dt>
            <dd className="tabular font-medium">{usage ? formatUsdNumber(usage.costUsd) : "–"}</dd>
          </div>
        </dl>
      ) : null}
    </button>
  );
});
