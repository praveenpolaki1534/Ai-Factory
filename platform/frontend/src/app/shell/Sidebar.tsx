import {
  ChevronsLeft,
  ChevronsRight,
  FolderKanban,
  LayoutDashboard,
  type LucideIcon,
  Plus,
  Settings,
  X,
} from "lucide-react";
import { NavLink } from "react-router";

import { projectUrl } from "@/app/shell/current-project";
import { FactoryMark } from "@/app/shell/FactoryMark";
import { VIEW_INFO } from "@/app/shell/nav-items";
import { useExecutionStore } from "@/features/execution/store";
import { StationLight } from "@/features/workflow/StationLight";
import { useStationStates } from "@/features/workflow/use-stations";
import {
  STATION_STATUS_LABEL,
  STATIONS,
  type StationId,
  type StationState,
} from "@/features/workflow/stations";
import { cn } from "@/lib/utils";

interface Item {
  label: string;
  icon: LucideIcon;
  to: string;
  end?: boolean;
  disabledReason?: string;
}

interface SidebarProps {
  projectId: string | null;
  projectName: string | null;
  collapsed: boolean;
  onToggleCollapsed: () => void;
  /** Mobile drawer mode: full labels, close button. */
  drawer?: boolean;
  onClose?: () => void;
  canCreate: boolean;
}

export function Sidebar({
  projectId,
  projectName,
  collapsed,
  onToggleCollapsed,
  drawer = false,
  onClose,
  canCreate,
}: SidebarProps) {
  const compact = collapsed && !drawer;
  const navigate = onClose ? { onNavigate: onClose } : {};
  const workspace: Item[] = [
    { label: "Overview", icon: LayoutDashboard, to: "/", end: true },
    { label: "My Projects", icon: FolderKanban, to: "/projects", end: true },
  ];
  // Station lights need the open project's live run; a remembered project has none.
  const live = useExecutionStore() !== null;

  return (
    <aside
      aria-label="Main navigation"
      className={cn(
        "flex h-full flex-col bg-sidebar text-sidebar-foreground",
        drawer ? "w-[min(18rem,86vw)]" : compact ? "w-16" : "w-64",
        !drawer && "transition-[width] duration-200",
      )}
    >
      <div
        className={cn(
          "flex h-14 shrink-0 items-center gap-2.5",
          compact ? "justify-center px-2" : "px-4",
        )}
      >
        <FactoryMark className="size-7 shrink-0" />
        {compact ? null : (
          <span className="font-display text-[16px] font-semibold tracking-tight text-white">
            AI Factory
          </span>
        )}
        {drawer ? (
          <button
            type="button"
            aria-label="Close navigation"
            className="ml-auto rounded-md p-1.5 hover:bg-sidebar-hover max-sm:p-3 pointer-coarse:p-3"
            onClick={onClose}
          >
            <X aria-hidden="true" className="size-5" />
          </button>
        ) : null}
      </div>

      <nav
        aria-label="Main"
        className="flex-1 space-y-4 overflow-x-hidden overflow-y-auto px-2 pb-4"
      >
        <div className="space-y-1">
          <NewAppLink compact={compact} canCreate={canCreate} {...navigate} />
          <Group items={workspace} compact={compact} {...navigate} />
        </div>

        <div>
          {compact ? (
            <div className="mx-3 mb-2 border-t border-sidebar-border" />
          ) : (
            <div className="mb-1 flex items-center gap-2 px-3 pt-1">
              <span
                className={cn(
                  "min-w-0 flex-1 truncate text-[13px] font-medium",
                  projectName ? "text-white" : "text-sidebar-muted",
                )}
                title={projectName ?? undefined}
              >
                {projectName ?? "No project open"}
              </span>
            </div>
          )}
          {live && projectId ? (
            <LiveStations projectId={projectId} compact={compact} {...navigate} />
          ) : (
            <Stations projectId={projectId} states={null} compact={compact} {...navigate} />
          )}
        </div>
      </nav>

      <div className="shrink-0 space-y-1 border-t border-sidebar-border px-2 py-3">
        <Group
          items={[{ label: "Settings", icon: Settings, to: "/settings" }]}
          compact={compact}
          {...navigate}
        />
        {drawer ? null : (
          <button
            type="button"
            onClick={onToggleCollapsed}
            aria-label={compact ? "Expand navigation" : "Collapse navigation"}
            title={compact ? "Expand navigation" : "Collapse navigation"}
            className={cn(
              "flex w-full items-center gap-3 rounded-md px-3 py-2 text-sm text-sidebar-muted hover:bg-sidebar-hover hover:text-white",
              compact && "justify-center px-0",
            )}
          >
            {compact ? (
              <ChevronsRight aria-hidden="true" className="size-4" />
            ) : (
              <>
                <ChevronsLeft aria-hidden="true" className="size-4" /> Collapse
              </>
            )}
          </button>
        )}
      </div>
    </aside>
  );
}

/** The way into a new build: set apart from navigation, with the work light on its icon. */
function NewAppLink({
  compact,
  canCreate,
  onNavigate,
}: {
  compact: boolean;
  canCreate: boolean;
  onNavigate?: () => void;
}) {
  const label = "Build New Application";
  const icon = (
    <span className="flex size-6 shrink-0 items-center justify-center rounded-md bg-signal text-signal-foreground">
      <Plus aria-hidden="true" className="size-4" strokeWidth={2.5} />
    </span>
  );
  const base = cn(
    "flex items-center gap-3 rounded-lg border border-sidebar-border px-2 py-1.5 text-sm font-medium text-white",
    compact && "justify-center border-transparent px-0",
  );
  if (!canCreate) {
    return (
      <span
        aria-disabled="true"
        title={`${label}: Your organization role cannot create projects`}
        className={cn(base, "cursor-not-allowed opacity-50")}
      >
        {icon}
        {compact ? (
          <span className="sr-only">{label}</span>
        ) : (
          <span className="truncate">{label}</span>
        )}
      </span>
    );
  }
  return (
    <NavLink
      to="/projects/new"
      end
      title={compact ? label : undefined}
      onClick={onNavigate}
      className={({ isActive }) =>
        cn(base, "transition-colors hover:bg-sidebar-hover", isActive && "bg-sidebar-active")
      }
    >
      {icon}
      {compact ? (
        <span className="sr-only">{label}</span>
      ) : (
        <span className="truncate">{label}</span>
      )}
    </NavLink>
  );
}

function LiveStations(props: { projectId: string; compact: boolean; onNavigate?: () => void }) {
  const states = useStationStates();
  return <Stations {...props} states={states} />;
}

function Stations({
  projectId,
  states,
  compact,
  onNavigate,
}: {
  projectId: string | null;
  states: Record<StationId, StationState> | null;
  compact: boolean;
  onNavigate?: () => void;
}) {
  return (
    <div className="space-y-2.5">
      {STATIONS.map((station) => {
        const state = states?.[station.id] ?? null;
        const items: Item[] = station.views.map((view) => ({
          label: VIEW_INFO[view].label,
          icon: VIEW_INFO[view].icon,
          to: projectId ? projectUrl(projectId, view) : "/projects",
          end: true,
          ...(projectId ? {} : { disabledReason: "Open a project first" }),
        }));
        const status = state && state.status !== "not_planned" ? state.status : null;
        return (
          <section key={station.id} aria-label={`${station.label} station`}>
            {compact ? (
              <div
                className="flex h-3 items-center justify-center"
                title={`${station.label}${status ? `: ${STATION_STATUS_LABEL[status]}` : ""}`}
              >
                {status ? (
                  <StationLight status={status} className="text-sidebar-muted" />
                ) : (
                  <span aria-hidden="true" className="h-px w-4 bg-sidebar-border" />
                )}
              </div>
            ) : (
              <div className="flex items-center gap-2 px-3 pb-1" title={station.blurb}>
                <span className="text-xs font-medium text-sidebar-muted">{station.label}</span>
                {status ? <StationLight status={status} className="text-sidebar-muted" /> : null}
                {state && state.total > 0 ? (
                  <span className="tabular ml-auto text-[11px] text-sidebar-muted">
                    {state.completed}/{state.total}
                  </span>
                ) : null}
              </div>
            )}
            <Group items={items} compact={compact} {...(onNavigate ? { onNavigate } : {})} />
          </section>
        );
      })}
    </div>
  );
}

function Group({
  items,
  compact,
  onNavigate,
}: {
  items: Item[];
  compact: boolean;
  onNavigate?: () => void;
}) {
  return (
    <ul className="space-y-px">
      {items.map(({ label, icon: Icon, to, end, disabledReason }) => (
        <li key={label}>
          {disabledReason ? (
            <span
              aria-disabled="true"
              title={`${label}: ${disabledReason}`}
              className={cn(
                "flex cursor-not-allowed items-center gap-3 rounded-md px-3 py-[5px] text-sm text-sidebar-muted/60",
                compact && "justify-center px-0 py-2",
              )}
            >
              <Icon aria-hidden="true" className="size-4 shrink-0" />
              {compact ? (
                <span className="sr-only">{label}</span>
              ) : (
                <span className="truncate">{label}</span>
              )}
            </span>
          ) : (
            <NavLink
              to={to}
              end={end ?? false}
              title={compact ? label : undefined}
              onClick={onNavigate}
              className={({ isActive }) =>
                cn(
                  "group relative flex items-center gap-3 rounded-md px-3 py-[5px] text-sm transition-colors hover:bg-sidebar-hover hover:text-white max-sm:py-2.5 pointer-coarse:py-2.5",
                  compact && "justify-center px-0 py-2",
                  isActive && "bg-sidebar-active font-medium text-white",
                )
              }
            >
              {({ isActive }) => (
                <>
                  <span
                    aria-hidden="true"
                    className={cn(
                      "absolute top-1.5 bottom-1.5 left-0 w-[3px] rounded-full bg-sidebar-accent transition-opacity",
                      isActive ? "opacity-100" : "opacity-0",
                    )}
                  />
                  <Icon
                    aria-hidden="true"
                    className={cn("size-4 shrink-0", isActive && "text-sidebar-accent")}
                  />
                  {compact ? (
                    <span className="sr-only">{label}</span>
                  ) : (
                    <span className="truncate">{label}</span>
                  )}
                </>
              )}
            </NavLink>
          )}
        </li>
      ))}
    </ul>
  );
}
