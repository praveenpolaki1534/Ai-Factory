import { LayoutGrid } from "lucide-react";
import { Link, NavLink, Outlet, useMatch, useParams } from "react-router";

import { projectUrl } from "@/app/shell/current-project";
import { VIEW_INFO } from "@/app/shell/nav-items";
import { StatusBadge, type Tone } from "@/components/status";
import { RobotAvatar } from "@/features/agents/RobotAvatar";
import type { RobotState } from "@/features/execution/model";
import { roleInfo } from "@/features/execution/roles";
import {
  activeRun,
  executionActions,
  useExecution,
  useExecutionStore,
  type StreamState,
} from "@/features/execution/store";
import { runStatusTone } from "@/features/projects/project-status";
import { StationLight } from "@/features/workflow/StationLight";
import { useStationStates } from "@/features/workflow/use-stations";
import { STATION_STATUS_LABEL, STATIONS, stationOfView } from "@/features/workflow/stations";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * `/projects/:projectId/*`. The index is the project overview (padded page); every other view gets
 * the station line (where the run is on Plan → Design → Build → Verify → Ship, and the pages of
 * the station you are in; 02 §8.3) and a full-height area.
 */
export function ProjectWorkspace() {
  const isIndex = useMatch("/projects/:projectId") !== null;
  if (isIndex) return <Outlet />;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <StationLine />
      <ViewingRunBanner />
      <div className="flex min-h-0 flex-1 flex-col">
        <Outlet />
      </div>
    </div>
  );
}

const CONNECTION: Record<StreamState, { tone: Tone; label: string }> = {
  idle: { tone: "idle", label: "Not connected" },
  connecting: { tone: "busy", label: "Connecting" },
  open: { tone: "ok", label: "Live" },
  reconnecting: { tone: "warn", label: "Reconnecting" },
  closed: { tone: "fail", label: "Offline" },
  unavailable: { tone: "idle", label: "Live updates unavailable" },
};

export function ConnectionBadge() {
  const connection = useExecution((s) => s.connection);
  const source = useExecution((s) => s.source);
  if (source === "demo") return <StatusBadge tone="warn" label="Simulated replay" />;
  const { tone, label } = CONNECTION[connection];
  return (
    <span aria-live="polite" title="Live updates connection">
      <StatusBadge tone={tone} label={label} />
    </span>
  );
}

function StationLine() {
  const { projectId = "" } = useParams();
  const match = useMatch("/projects/:projectId/:view/*");
  const current = stationOfView(match?.params.view);
  const states = useStationStates();

  return (
    <div className="shrink-0 border-b border-border bg-card">
      {/*
        Below xl: stations (and crew, connection) on one row, the station's pages on the next.
        From xl there is room for all of it on one row.
      */}
      <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 px-2 pt-1.5 md:px-4 xl:flex xl:h-12 xl:pt-0">
        <div className="flex min-w-0 items-center gap-1 xl:shrink-0">
          <NavLink
            to={projectUrl(projectId)}
            end
            title="Project overview"
            className="shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground max-sm:p-2.5 pointer-coarse:p-2.5"
          >
            <LayoutGrid aria-hidden="true" className="size-4" />
            <span className="sr-only">Project overview</span>
          </NavLink>
          {/* The line: five stations on one rail, the one you are in raised off it. */}
          <nav aria-label="Stations" className="relative flex min-w-0 flex-1 items-center">
            <span
              aria-hidden="true"
              className="absolute inset-x-3 top-1/2 h-px -translate-y-1/2 bg-border"
            />
            <ol className="relative flex min-w-0 flex-1 items-center gap-1">
              {STATIONS.map((station) => {
                const state = states[station.id];
                const here = current?.id === station.id;
                const status = state.status;
                const title = `${station.label}: ${STATION_STATUS_LABEL[status]}${
                  state.total > 0
                    ? `, ${String(state.completed)} of ${String(state.total)} tasks done`
                    : ""
                }`;
                return (
                  <li key={station.id} className="min-w-0 max-sm:flex-1">
                    <Link
                      to={projectUrl(projectId, station.views[0] ?? "office")}
                      title={title}
                      aria-current={here ? "location" : undefined}
                      className={cn(
                        "flex min-w-0 items-center justify-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors max-sm:gap-1 max-sm:px-1.5 max-sm:py-1.5",
                        here
                          ? "border-foreground bg-foreground text-background"
                          : "border-border bg-card text-muted-foreground hover:border-foreground/30 hover:text-foreground",
                      )}
                    >
                      <StationLight
                        status={status}
                        className={here ? "text-background" : "text-muted-foreground"}
                      />
                      <span className="truncate">{station.label}</span>
                      {state.total > 0 ? (
                        <span
                          className={cn(
                            "tabular hidden font-normal lg:inline",
                            here ? "text-background/70" : "text-muted-foreground",
                          )}
                        >
                          {state.completed}/{state.total}
                        </span>
                      ) : null}
                    </Link>
                  </li>
                );
              })}
            </ol>
          </nav>
        </div>

        {current ? (
          <nav
            aria-label={`${current.label} pages`}
            className="col-span-2 row-start-2 -mx-2 flex min-w-0 items-center gap-0.5 overflow-x-auto px-1 md:-mx-4 md:px-3 xl:mx-0 xl:flex-1 xl:border-l xl:border-border xl:px-0 xl:pl-3"
          >
            {current.views.map((view) => {
              const { label, short, icon: Icon } = VIEW_INFO[view];
              return (
                <NavLink
                  key={view}
                  to={projectUrl(projectId, view)}
                  title={label}
                  className={({ isActive }) =>
                    cn(
                      "relative inline-flex h-10 shrink-0 items-center gap-1.5 px-2.5 text-sm whitespace-nowrap text-muted-foreground hover:text-foreground xl:h-12",
                      isActive &&
                        "font-medium text-foreground after:absolute after:inset-x-2 after:bottom-0 after:h-0.5 after:rounded-full after:bg-accent",
                    )
                  }
                >
                  <Icon aria-hidden="true" className="size-4" />
                  <span className="hidden min-[1680px]:inline">{label}</span>
                  <span className="min-[1680px]:hidden">{short}</span>
                </NavLink>
              );
            })}
          </nav>
        ) : (
          <div className="hidden flex-1 xl:block" />
        )}

        <div className="col-start-2 row-start-1 hidden shrink-0 items-center gap-3 sm:flex">
          <Crew projectId={projectId} />
          <ConnectionBadge />
        </div>
      </div>
    </div>
  );
}

const AT_WORK: ReadonlySet<RobotState> = new Set([
  "working",
  "thinking",
  "collaborating",
  "reviewing",
  "testing",
  "debugging",
]);

/** Who is at work right now: their portraits, lit, linking to the workforce. */
function Crew({ projectId }: { projectId: string }) {
  const agents = useExecution((s) => s.agents);
  const working = Object.values(agents).filter((a) => AT_WORK.has(a.robot));
  if (working.length === 0) return null;
  const names = working.map((a) => roleInfo(a.role).name).join(", ");
  return (
    <Link
      to={projectUrl(projectId, "agents")}
      title={`At work: ${names}`}
      className="hidden items-center gap-2 rounded-full py-0.5 pr-2.5 pl-1 text-xs hover:bg-muted lg:flex"
    >
      <span className="flex items-center">
        {working.slice(0, 4).map((a, i) => (
          <span
            key={a.role}
            className={cn("rounded-full bg-signal-soft ring-2 ring-card", i > 0 && "-ml-2")}
          >
            <RobotAvatar role={a.role} state={a.robot} size={24} />
          </span>
        ))}
      </span>
      <span className="tabular font-medium whitespace-nowrap">{working.length} at work</span>
    </Link>
  );
}

/** Shown while an earlier run is being looked at instead of the current one. */
function ViewingRunBanner() {
  const store = useExecutionStore();
  const viewRunId = useExecution((s) => s.viewRunId);
  const run = useExecution((s) => s.run);
  const current = useExecution(activeRun);
  if (!store || viewRunId === null || run?.id !== viewRunId) return null;
  return (
    <div
      role="status"
      className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-warning-fill/40 bg-warning-fill/10 px-3 py-1.5 text-sm md:px-4"
    >
      <span>
        You are looking at run #{run.run_no}, {runStatusTone(run.status).label.toLowerCase()}
        {run.completed_at ? ` on ${formatDateTime(run.completed_at)}` : ""}. Its events are replayed
        from history.
        {current && current.id !== run.id ? ` Run #${String(current.run_no)} is going on now.` : ""}
      </span>
      <button
        type="button"
        className="font-medium text-accent hover:underline"
        onClick={() => {
          executionActions.viewRun(store, null);
        }}
      >
        Back to the current run
      </button>
    </div>
  );
}
