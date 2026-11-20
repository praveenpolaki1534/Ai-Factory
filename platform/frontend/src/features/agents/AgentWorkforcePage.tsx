import { useEffect, useState } from "react";
import { useShallow } from "zustand/react/shallow";

import { Select } from "@/components/ui/field";
import { AgentPanel } from "@/features/agents/AgentPanel";
import { AgentRoster, type RosterFilter } from "@/features/agents/AgentRoster";
import { DEPARTMENTS, type DepartmentId } from "@/features/execution/roles";
import { useExecution } from "@/features/execution/store";
import { useOfficeUi } from "@/features/office/office-ui";
import { isActiveState } from "@/features/office/robot-state";
import { RunProgress } from "@/features/office/RunProgress";
import { RunSummary } from "@/features/office/RunSummary";
import { cn } from "@/lib/utils";

const FILTERS: { id: RosterFilter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "active", label: "Working" },
  { id: "attention", label: "Needs attention" },
  { id: "done", label: "Done" },
  { id: "idle", label: "Idle" },
];

/** `/projects/:projectId/agents`: the whole workforce with live status, tokens and cost. */
export function AgentWorkforcePage() {
  const [department, setDepartment] = useState<DepartmentId | "all">("all");
  const [filter, setFilter] = useState<RosterFilter>("all");
  const selected = useOfficeUi((s) => s.selectedRole);
  const select = useOfficeUi((s) => s.select);
  const counts = useExecution(
    useShallow((s) => {
      const views = Object.values(s.agents);
      return {
        all: views.length,
        active: views.filter((v) => isActiveState(v.robot)).length,
        attention: views.filter((v) => v.robot === "failed" || v.robot === "waiting").length,
        done: views.filter((v) => v.robot === "completed").length,
        idle: views.filter((v) => v.robot === "idle").length,
      };
    }),
  );
  useEffect(
    () => () => {
      select(null);
    },
    [select],
  );

  return (
    <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-4 md:p-6">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-2xl font-bold tracking-tight">Agent workforce</h1>
            <p className="text-sm text-muted-foreground">
              One agent per role. Status, tokens and cost come from the current run.
            </p>
          </div>
          <Select
            aria-label="Department"
            className="w-auto"
            value={department}
            onChange={(e) => {
              setDepartment(e.target.value as DepartmentId | "all");
            }}
          >
            <option value="all">All departments</option>
            {DEPARTMENTS.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </Select>
        </div>
        <RunProgress />
        <RunSummary />
        <div role="radiogroup" aria-label="Agent status" className="flex flex-wrap gap-1.5">
          {FILTERS.map((f) => (
            <button
              key={f.id}
              type="button"
              role="radio"
              aria-checked={filter === f.id}
              onClick={() => {
                setFilter(f.id);
              }}
              className={cn(
                "rounded-full border px-3 py-1 text-sm max-sm:py-2 pointer-coarse:py-2",
                filter === f.id
                  ? "border-accent bg-accent-soft font-medium text-accent dark:text-[#93c0ff]"
                  : "border-border text-muted-foreground hover:text-foreground",
              )}
            >
              {f.label} <span className="tabular">{counts[f.id]}</span>
            </button>
          ))}
        </div>
        <AgentRoster department={department} filter={filter} />
      </div>
      {selected ? (
        <AgentPanel
          role={selected}
          className="min-h-[24rem] border-t border-border lg:w-[400px] lg:shrink-0 lg:border-t-0 lg:border-l"
          onClose={() => {
            select(null);
          }}
        />
      ) : null}
    </div>
  );
}
