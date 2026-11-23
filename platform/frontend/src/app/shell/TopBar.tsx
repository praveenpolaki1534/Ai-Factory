import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronDown, Copy, LogOut, Menu, Monitor, Moon, Search, Sun } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { canTry, useEndpoint } from "@/api/capabilities";
import { api, call } from "@/api/http";
import { useCommandBar } from "@/app/shell/command-store";
import { ExecutionControls } from "@/app/shell/ExecutionControls";
import { NotificationCenter } from "@/app/shell/NotificationCenter";
import { projectUrl } from "@/app/shell/current-project";
import { StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Select } from "@/components/ui/field";
import { Popover } from "@/components/ui/popover";
import { executionActions, useExecutionStore, useExecution } from "@/features/execution/store";
import { humanize } from "@/features/execution/roles";
import { ProjectBudgetMeter } from "@/features/budgets/ProjectBudgetMeter";
import { InboxButton } from "@/features/inbox/Inbox";
import { isTerminalRun } from "@/features/execution/queries";
import { projectStatusTone, runStatusTone } from "@/features/projects/project-status";
import {
  type Project,
  projectKeys,
  useProject,
  useProjectSummary,
} from "@/features/projects/queries";
import { useSession } from "@/features/session/org-context";
import { useLogout } from "@/features/session/queries";
import { formatCount, formatDateTime, shortId } from "@/lib/format";
import { formatUsd } from "@/lib/money";
import { applyTheme, readTheme, type ThemeChoice } from "@/lib/theme";
import { cn } from "@/lib/utils";

interface TopBarProps {
  projectId: string | null;
  onOpenNavigation: () => void;
}

export function TopBar({ projectId, onOpenNavigation }: TopBarProps) {
  const project = useProject(projectId ?? "");
  const data = projectId ? project.data : undefined;
  const inProject = useExecutionStore() !== null;
  return (
    // No backdrop filter on phones: it would become the containing block of the bottom-sheet
    // popovers (position: fixed) and pin them to the header instead of the screen.
    <header className="sticky top-0 z-40 flex h-14 shrink-0 items-center gap-2 border-b border-border bg-card px-3 sm:bg-card/90 sm:backdrop-blur-md md:px-4">
      <button
        type="button"
        aria-label="Open navigation"
        className="rounded-md p-2 text-muted-foreground hover:bg-muted hover:text-foreground max-sm:p-2.5 md:hidden"
        onClick={onOpenNavigation}
      >
        <Menu aria-hidden="true" className="size-5" />
      </button>

      {projectId ? <ProjectSwitcher project={data} projectId={projectId} /> : <OrgSwitcher />}
      {data && inProject ? <RunChip /> : null}

      <div className="ml-auto flex min-w-0 items-center gap-1.5 md:gap-2">
        <JumpButton wide={!(data && inProject)} />
        {data && inProject ? (
          <>
            <AiModeSelect project={data} />
            <UsageChip projectId={data.id} />
            <LiveBudgetMeter projectId={data.id} />
            <ExecutionControls projectId={data.id} projectName={data.name} myRole={data.my_role} />
          </>
        ) : null}
        {data && inProject ? <InboxButton projectId={data.id} myRole={data.my_role} /> : null}
        <NotificationCenter />
        <UserMenu />
      </div>
    </header>
  );
}

const IS_MAC = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.userAgent);

/**
 * Opens the command bar. Outside a project the bar has room for a search-like field; inside one
 * the run controls need the width, so it is an icon until very wide screens.
 */
function JumpButton({ wide }: { wide: boolean }) {
  const setOpen = useCommandBar((s) => s.setOpen);
  const shortcut = IS_MAC ? "⌘K" : "Ctrl K";
  return (
    <button
      type="button"
      aria-label={`Jump to a page, project or setting (${shortcut})`}
      title={`Jump to… (${shortcut})`}
      aria-keyshortcuts={IS_MAC ? "Meta+K" : "Control+K"}
      onClick={() => {
        setOpen(true);
      }}
      className={cn(
        "flex shrink-0 items-center gap-2 rounded-lg text-sm text-muted-foreground transition-colors hover:text-foreground",
        "size-9 justify-center hover:bg-muted max-sm:size-10 pointer-coarse:size-10",
        wide
          ? "md:h-9 md:w-56 md:justify-start md:border md:border-border md:bg-background md:px-3 md:hover:bg-background md:hover:border-foreground/25 lg:w-72"
          : "min-[1800px]:h-9 min-[1800px]:w-56 min-[1800px]:justify-start min-[1800px]:border min-[1800px]:border-border min-[1800px]:bg-background min-[1800px]:px-3",
      )}
    >
      <Search aria-hidden="true" className="size-[18px] shrink-0" />
      <span
        className={cn(
          "hidden min-w-0 flex-1 truncate text-left",
          wide ? "md:block" : "min-[1800px]:block",
        )}
      >
        Jump to…
      </span>
      <kbd
        className={cn(
          "hidden shrink-0 rounded border border-border px-1.5 text-[11px] leading-5",
          wide ? "md:inline" : "min-[1800px]:inline",
        )}
      >
        {shortcut}
      </kbd>
    </button>
  );
}

function OrgSwitcher() {
  const session = useSession();
  if (session.me.organizations.length > 1) {
    return (
      <label className="flex min-w-0 items-center gap-2 text-sm">
        <span className="hidden text-muted-foreground sm:inline">Organization</span>
        <Select
          className="w-auto max-w-48"
          value={session.org?.id ?? ""}
          onChange={(e) => {
            session.selectOrg(e.target.value);
          }}
        >
          {session.me.organizations.map((o) => (
            <option key={o.id} value={o.id}>
              {o.name} ({o.role})
            </option>
          ))}
        </Select>
      </label>
    );
  }
  return session.org ? (
    <span className="truncate text-sm font-medium">{session.org.name}</span>
  ) : null;
}

function ProjectSwitcher({
  project,
  projectId,
}: {
  project: Project | undefined;
  projectId: string;
}) {
  const { org } = useSession();
  const navigate = useNavigate();
  const recent = useProjectSummary(org?.id ?? "");
  const status = project ? projectStatusTone(project.status) : null;
  return (
    <div className="flex min-w-0 items-center gap-2">
      <Popover
        label="Switch project"
        align="start"
        rootClassName="min-w-0"
        trigger={(props) => (
          <button
            {...props}
            type="button"
            className="flex max-w-full min-w-0 items-center gap-1.5 rounded-md px-2 py-1.5 text-sm font-semibold hover:bg-muted max-sm:py-2.5 pointer-coarse:py-2.5"
          >
            <span className="truncate">{project?.name ?? "Loading project…"}</span>
            <ChevronDown aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
          </button>
        )}
      >
        {(close) => (
          <div className="py-2">
            <p className="px-4 pb-2 text-xs text-muted-foreground">Recent projects</p>
            <ul className="max-h-72 overflow-y-auto">
              {(recent.data?.items ?? []).slice(0, 12).map((p) => (
                <li key={p.id}>
                  <button
                    type="button"
                    className={cn(
                      "flex w-full items-center justify-between gap-3 px-4 py-2 text-left text-sm hover:bg-muted",
                      p.id === projectId && "font-medium",
                    )}
                    onClick={() => {
                      close();
                      void navigate(projectUrl(p.id, "office"));
                    }}
                  >
                    <span className="truncate">{p.name}</span>
                    {p.id === projectId ? (
                      <Check aria-hidden="true" className="size-4 text-accent" />
                    ) : null}
                  </button>
                </li>
              ))}
            </ul>
            <div className="border-t border-border px-4 pt-2">
              <Link to="/projects" onClick={close} className="text-sm text-accent hover:underline">
                All projects
              </Link>
            </div>
          </div>
        )}
      </Popover>
      {status ? (
        // From 1800 px only, never squeezed: below that the name needs the room, and the run
        // chip's status (from 1440 px) says much the same.
        <span className="hidden shrink-0 min-[1800px]:inline-flex">
          <StatusBadge tone={status.tone} label={status.label} />
        </span>
      ) : null}
    </div>
  );
}

function RunChip() {
  const run = useExecution((s) => s.run);
  const runs = useExecution((s) => s.runs);
  const viewRunId = useExecution((s) => s.viewRunId);
  const store = useExecutionStore();
  const [copied, setCopied] = useState(false);
  if (!run)
    return (
      <span className="hidden text-xs text-muted-foreground min-[1440px]:inline">No runs yet</span>
    );
  const status = runStatusTone(run.status);
  const choose = (id: string | null) => {
    if (store) executionActions.viewRun(store, id);
  };
  return (
    // From 1440 px, where the project name still has room; it keeps its size on one line and the
    // name is what gives way (it truncates).
    <div className="hidden shrink-0 items-center gap-2 rounded-md border border-border px-1 py-0.5 text-xs whitespace-nowrap min-[1440px]:flex">
      <Popover
        label="Choose a run"
        align="start"
        className="w-80"
        trigger={(props) => (
          <button
            {...props}
            type="button"
            aria-label={`Run #${String(run.run_no)}. Choose another run`}
            className="inline-flex items-center gap-1 rounded px-1 py-0.5 font-medium hover:bg-muted"
          >
            Run #{run.run_no}
            <ChevronDown aria-hidden="true" className="size-3.5 text-muted-foreground" />
          </button>
        )}
      >
        {(close) => (
          <div className="py-2 text-sm">
            <button
              type="button"
              className={cn(
                "flex w-full items-center justify-between px-4 py-2 text-left hover:bg-muted",
                viewRunId === null && "font-medium",
              )}
              onClick={() => {
                choose(null);
                close();
              }}
            >
              Follow the current run
              {viewRunId === null ? (
                <Check aria-hidden="true" className="size-4 text-accent" />
              ) : null}
            </button>
            <ul className="max-h-72 overflow-y-auto border-t border-border">
              {runs.map((r) => {
                const tone = runStatusTone(r.status);
                return (
                  <li key={r.id}>
                    <button
                      type="button"
                      className={cn(
                        "flex w-full items-center gap-2 px-4 py-2 text-left hover:bg-muted",
                        viewRunId === r.id && "bg-accent-soft/60",
                      )}
                      onClick={() => {
                        choose(r.id);
                        close();
                      }}
                    >
                      <span className="min-w-0 flex-1">
                        <span className="font-medium">#{r.run_no}</span>{" "}
                        <span className="text-muted-foreground">
                          {humanize(r.kind).toLowerCase()}
                        </span>
                        <span className="block text-xs text-muted-foreground">
                          {formatDateTime(r.started_at ?? r.created_at)}
                        </span>
                      </span>
                      <StatusBadge
                        tone={tone.tone === "busy" ? "ok" : tone.tone}
                        label={tone.label}
                      />
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </Popover>
      <button
        type="button"
        title={`Execution ID ${run.id}. Copy`}
        aria-label={`Copy execution ID ${run.id}`}
        // From 1800 px only: below that the bar has no room for it next to the controls.
        className="hidden items-center gap-1 font-mono text-muted-foreground hover:text-foreground min-[1800px]:inline-flex"
        onClick={() => {
          void navigator.clipboard.writeText(run.id).then(() => {
            setCopied(true);
            setTimeout(() => {
              setCopied(false);
            }, 1500);
          });
        }}
      >
        {shortId(run.id)}
        {copied ? (
          <Check aria-hidden="true" className="size-3" />
        ) : (
          <Copy aria-hidden="true" className="size-3" />
        )}
      </button>
      {isTerminalRun(run) || run.status !== "running" ? (
        <StatusBadge tone={status.tone} label={status.label} />
      ) : null}
    </div>
  );
}

const AI_MODES = [
  { value: "economy", label: "Economy" },
  { value: "balanced", label: "Balanced" },
  { value: "quality", label: "Max quality" },
] as const;

/** Project AI mode: how the router picks model tiers for every agent (06). */
function AiModeSelect({ project }: { project: Project }) {
  const client = useQueryClient();
  // PATCH /projects/{id} needs a project maintainer (13 §2.5).
  const editable = project.my_role === "maintainer";
  const update = useMutation({
    mutationFn: (aiMode: Project["ai_mode"]) =>
      call(
        api.PATCH("/api/v1/projects/{project_id}", {
          params: { path: { project_id: project.id } },
          body: { ai_mode: aiMode },
        }),
      ),
    onSuccess: (updated) => {
      client.setQueryData(projectKeys.detail(project.id), updated);
      toast.ok(
        "Model routing updated",
        `New agent calls use ${AI_MODES.find((m) => m.value === updated.ai_mode)?.label ?? updated.ai_mode} mode.`,
      );
    },
    onError: (error) => {
      toast.error("Could not change the AI mode", error);
    },
  });
  return (
    <label
      className="hidden items-center gap-1.5 text-xs xl:flex"
      title="Which model tiers agents use (economy, balanced or quality)"
    >
      <span className="hidden text-muted-foreground min-[1800px]:inline">Models</span>
      <Select
        aria-label="AI mode"
        className="h-8 w-auto py-0 text-xs"
        value={project.ai_mode}
        disabled={!editable || update.isPending}
        onChange={(e) => {
          update.mutate(e.target.value as Project["ai_mode"]);
        }}
      >
        {AI_MODES.map((m) => (
          <option key={m.value} value={m.value}>
            {m.label}
          </option>
        ))}
      </Select>
    </label>
  );
}

/** The budget meter refreshes faster while a run is spending. */
function LiveBudgetMeter({ projectId }: { projectId: string }) {
  const run = useExecution((s) => s.run);
  return <ProjectBudgetMeter projectId={projectId} live={run !== null && !isTerminalRun(run)} />;
}

/** Tokens and spend for the project from the usage ledger (`GET /projects/{id}/cost`). */
function UsageChip({ projectId }: { projectId: string }) {
  const run = useExecution((s) => s.run);
  const live = run !== null && !isTerminalRun(run);
  // Not every backend build serves the cost ledger yet; ask only when it does.
  const served = useEndpoint("GET /api/v1/projects/{project_id}/cost");
  const cost = useQuery({
    enabled: canTry(served),
    queryKey: ["project", projectId, "cost"],
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/cost", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    refetchInterval: live ? 20_000 : false,
  });
  if (!cost.data) return null;
  const t = cost.data.tokens;
  const total = t.input + t.output + t.cache_read + t.cache_write;
  return (
    <Link
      to={projectUrl(projectId, "usage")}
      className="tabular hidden items-center gap-3 rounded-md px-2 py-1 text-xs hover:bg-muted xl:flex"
      title="Token usage and estimated AI cost for this project"
    >
      <span>
        <span className="text-muted-foreground">Tokens </span>
        <span className="font-medium">{formatCount(total)}</span>
      </span>
      <span>
        <span className="text-muted-foreground">Cost </span>
        <span className="font-medium">{formatUsd(cost.data.spent_usd)}</span>
      </span>
    </Link>
  );
}

const THEMES: { value: ThemeChoice; label: string; icon: typeof Sun }[] = [
  { value: "light", label: "Light theme", icon: Sun },
  { value: "dark", label: "Dark theme", icon: Moon },
  { value: "system", label: "System theme", icon: Monitor },
];

export function ThemeSwitch() {
  const [theme, setTheme] = useState<ThemeChoice>(readTheme);
  return (
    <div
      role="radiogroup"
      aria-label="Theme"
      className="inline-flex rounded-lg border border-border p-0.5"
    >
      {THEMES.map(({ value, label, icon: Icon }) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={theme === value}
          aria-label={label}
          title={label}
          className={cn(
            "rounded-md p-1.5 text-muted-foreground hover:text-foreground max-sm:p-2 pointer-coarse:p-2",
            theme === value && "bg-muted text-foreground shadow-[inset_0_0_0_1px_var(--border)]",
          )}
          onClick={() => {
            applyTheme(value);
            setTheme(value);
            window.dispatchEvent(new Event("aifp:theme"));
          }}
        >
          <Icon aria-hidden="true" className="size-4" />
        </button>
      ))}
    </div>
  );
}

function UserMenu() {
  const session = useSession();
  const navigate = useNavigate();
  const logout = useLogout();
  const name = session.me.user.display_name;
  const initials = name
    .split(/\s+/)
    .map((part) => part.charAt(0))
    .join("")
    .slice(0, 2)
    .toUpperCase();
  return (
    <Popover
      label="Account"
      trigger={(props) => (
        <button
          {...props}
          type="button"
          aria-label={`Account: ${name}`}
          className="flex size-8 items-center justify-center rounded-full bg-primary text-xs font-semibold text-primary-foreground hover:opacity-90 max-sm:size-10 pointer-coarse:size-10"
        >
          {initials || "?"}
        </button>
      )}
    >
      {(close) => (
        <div className="py-2 text-sm">
          <div className="border-b border-border px-4 pb-3">
            <p className="font-medium">{name}</p>
            <p className="truncate text-muted-foreground">{session.me.user.email}</p>
            {session.org ? (
              <p className="mt-1 text-xs text-muted-foreground">
                {session.org.name}, {session.org.role}
              </p>
            ) : null}
          </div>
          <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-2.5">
            <span className="text-muted-foreground">Theme</span>
            <ThemeSwitch />
          </div>
          <ul className="py-1">
            <li>
              <Link
                to="/settings/account"
                onClick={close}
                className="block px-4 py-2 hover:bg-muted"
              >
                Your account
              </Link>
            </li>
            <li>
              <Link
                to="/settings/tokens"
                onClick={close}
                className="block px-4 py-2 hover:bg-muted"
              >
                Personal API tokens
              </Link>
            </li>
            <li>
              <Link to="/settings" onClick={close} className="block px-4 py-2 hover:bg-muted">
                Settings
              </Link>
            </li>
          </ul>
          <div className="border-t border-border pt-1">
            <button
              type="button"
              disabled={logout.isPending}
              className="flex w-full items-center gap-2 px-4 py-2 text-left hover:bg-muted"
              onClick={() => {
                close();
                logout.mutate(undefined, {
                  onSettled: () => void navigate("/login", { replace: true }),
                });
              }}
            >
              <LogOut aria-hidden="true" className="size-4" /> Sign out
            </button>
          </div>
        </div>
      )}
    </Popover>
  );
}
