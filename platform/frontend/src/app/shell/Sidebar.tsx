import {
  BookOpen,
  Bot,
  Building2,
  ChartColumn,
  ChevronsLeft,
  ClipboardList,
  ChevronsRight,
  FileCode,
  FlaskConical,
  FolderKanban,
  History,
  KanbanSquare,
  LayoutDashboard,
  ListChecks,
  ListTree,
  type LucideIcon,
  MonitorPlay,
  Network,
  PackageCheck,
  Palette,
  PackagePlus,
  Settings,
  SquareTerminal,
  X,
  ScanSearch,
} from "lucide-react";
import { NavLink } from "react-router";

import { type ProjectView, projectUrl } from "@/app/shell/current-project";
import { FactoryMark } from "@/app/shell/FactoryMark";
import { cn } from "@/lib/utils";

interface Item {
  label: string;
  icon: LucideIcon;
  to: string;
  end?: boolean;
  disabledReason?: string;
}

const PROJECT_ITEMS: { view: ProjectView; label: string; icon: LucideIcon }[] = [
  { view: "office", label: "Virtual Office", icon: Building2 },
  { view: "agents", label: "Agent Workforce", icon: Bot },
  { view: "files", label: "Project Files", icon: FileCode },
  { view: "analysis", label: "Source Analysis", icon: ScanSearch },
  { view: "knowledge", label: "Knowledge Base", icon: BookOpen },
  { view: "work-items", label: "Work Items", icon: KanbanSquare },
  { view: "architecture", label: "Architecture", icon: Network },
  { view: "scope", label: "Scope", icon: ListTree },
  { view: "brand", label: "Look & Feel", icon: Palette },
  { view: "requirements", label: "Requirements", icon: ClipboardList },
  { view: "tasks", label: "Task Manager", icon: ListChecks },
  { view: "preview", label: "Live Preview", icon: MonitorPlay },
  { view: "logs", label: "Terminal & Logs", icon: SquareTerminal },
  { view: "tests", label: "Testing Center", icon: FlaskConical },
  { view: "usage", label: "Token & Cost Analytics", icon: ChartColumn },
  { view: "versions", label: "Version History", icon: History },
  { view: "delivery", label: "Delivery", icon: PackageCheck },
];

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
  const workspace: Item[] = [
    { label: "Overview", icon: LayoutDashboard, to: "/", end: true },
    { label: "My Projects", icon: FolderKanban, to: "/projects", end: true },
    {
      label: "Build New Application",
      icon: PackagePlus,
      to: "/projects/new",
      end: true,
      ...(canCreate ? {} : { disabledReason: "Your organization role cannot create projects" }),
    },
  ];
  const project: Item[] = PROJECT_ITEMS.map((item) => ({
    label: item.label,
    icon: item.icon,
    to: projectId ? projectUrl(projectId, item.view) : "/projects",
    end: true,
    ...(projectId ? {} : { disabledReason: "Open a project first" }),
  }));

  return (
    <aside
      aria-label="Main navigation"
      className={cn(
        "flex h-full flex-col bg-sidebar text-sidebar-foreground",
        drawer ? "w-72" : compact ? "w-16" : "w-64",
        !drawer && "transition-[width] duration-200",
      )}
    >
      <div
        className={cn(
          "flex h-14 shrink-0 items-center gap-2.5 border-b border-sidebar-border",
          compact ? "justify-center px-2" : "px-4",
        )}
      >
        <FactoryMark className="size-7 shrink-0" />
        {compact ? null : (
          <span className="text-[15px] font-semibold tracking-tight text-white">AI Factory</span>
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

      <nav aria-label="Main" className="flex-1 space-y-5 overflow-y-auto px-2 py-4">
        <Group items={workspace} compact={compact} {...(onClose ? { onNavigate: onClose } : {})} />
        <div>
          {compact ? (
            <div className="mx-3 mb-2 border-t border-sidebar-border" />
          ) : (
            <p
              className="mb-1.5 truncate px-3 text-xs text-sidebar-muted"
              title={projectName ?? undefined}
            >
              {projectName ?? "No project open"}
            </p>
          )}
          <Group items={project} compact={compact} {...(onClose ? { onNavigate: onClose } : {})} />
        </div>
      </nav>

      <div className="shrink-0 space-y-1 border-t border-sidebar-border px-2 py-3">
        <Group
          items={[{ label: "Settings", icon: Settings, to: "/settings" }]}
          compact={compact}
          {...(onClose ? { onNavigate: onClose } : {})}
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
    <ul className="space-y-0.5">
      {items.map(({ label, icon: Icon, to, end, disabledReason }) => (
        <li key={label}>
          {disabledReason ? (
            <span
              aria-disabled="true"
              title={`${label}: ${disabledReason}`}
              className={cn(
                "flex cursor-not-allowed items-center gap-3 rounded-md px-3 py-2 text-sm text-sidebar-muted/70",
                compact && "justify-center px-0",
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
                  "group relative flex items-center gap-3 rounded-md px-3 py-2 text-sm transition-colors hover:bg-sidebar-hover hover:text-white",
                  compact && "justify-center px-0",
                  isActive && "bg-sidebar-active font-medium text-white",
                )
              }
            >
              {({ isActive }) => (
                <>
                  <span
                    aria-hidden="true"
                    className={cn(
                      "absolute top-1.5 bottom-1.5 left-0 w-0.5 rounded-full bg-accent transition-opacity",
                      isActive ? "opacity-100" : "opacity-0",
                    )}
                  />
                  <Icon
                    aria-hidden="true"
                    className={cn("size-4 shrink-0", isActive && "text-[#7fb0ff]")}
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
