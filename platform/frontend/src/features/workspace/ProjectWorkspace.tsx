import {
  Building2,
  FileCode,
  FlaskConical,
  LayoutGrid,
  type LucideIcon,
  MonitorPlay,
  SquareTerminal,
} from "lucide-react";
import { NavLink, Outlet, useMatch, useParams } from "react-router";

import { type ProjectView, projectUrl } from "@/app/shell/current-project";
import { StatusBadge, type Tone } from "@/components/status";
import {
  activeRun,
  executionActions,
  useExecution,
  useExecutionStore,
  type StreamState,
} from "@/features/execution/store";
import { runStatusTone } from "@/features/projects/project-status";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const SWITCHER: { view: ProjectView; label: string; icon: LucideIcon }[] = [
  { view: "office", label: "Virtual Office", icon: Building2 },
  { view: "preview", label: "Application Preview", icon: MonitorPlay },
  { view: "files", label: "Code Editor", icon: FileCode },
  { view: "logs", label: "Terminal", icon: SquareTerminal },
  { view: "tests", label: "Testing Results", icon: FlaskConical },
];

/**
 * `/projects/:projectId/*`. The index is the project overview (padded page); every other view gets
 * the workspace switcher (02 §8.3) and a full-height area.
 */
export function ProjectWorkspace() {
  const isIndex = useMatch("/projects/:projectId") !== null;
  if (isIndex) return <Outlet />;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <WorkspaceStrip />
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

function WorkspaceStrip() {
  const { projectId = "" } = useParams();
  return (
    <div className="flex h-11 shrink-0 items-center gap-2 border-b border-border bg-card px-2 md:px-4">
      <nav
        aria-label="Workspace views"
        className="flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto"
      >
        <NavLink
          to={projectUrl(projectId)}
          end
          title="Project overview"
          className="mr-1 shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground max-sm:p-3 pointer-coarse:p-3"
        >
          <LayoutGrid aria-hidden="true" className="size-4" />
          <span className="sr-only">Project overview</span>
        </NavLink>
        {SWITCHER.map(({ view, label, icon: Icon }) => (
          <NavLink
            key={view}
            to={projectUrl(projectId, view)}
            className={({ isActive }) =>
              cn(
                "inline-flex shrink-0 items-center gap-1.5 rounded-md px-2.5 py-1.5 text-sm whitespace-nowrap max-sm:py-2.5 pointer-coarse:py-2.5 text-muted-foreground hover:bg-muted hover:text-foreground",
                isActive && "bg-accent-soft font-medium text-accent dark:text-[#93c0ff]",
              )
            }
          >
            <Icon aria-hidden="true" className="size-4" />
            <span className="hidden sm:inline">{label}</span>
            <span className="sm:hidden">{label.split(" ").at(-1)}</span>
          </NavLink>
        ))}
      </nav>
      <ConnectionBadge />
    </div>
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
