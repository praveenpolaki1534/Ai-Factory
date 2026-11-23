import {
  CornerDownLeft,
  FolderKanban,
  FolderOpen,
  LayoutDashboard,
  type LucideIcon,
  Monitor,
  Moon,
  PackagePlus,
  Search,
  Settings,
  Sun,
} from "lucide-react";
import { type KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";

import { useCommandBar, useCommandShortcut } from "@/app/shell/command-store";
import { PROJECT_VIEWS, projectUrl } from "@/app/shell/current-project";
import { VIEW_INFO } from "@/app/shell/nav-items";
import { useProjectSummary } from "@/features/projects/queries";
import { useSession } from "@/features/session/org-context";
import { settingsGroups } from "@/features/settings/sections";
import { stationOfView } from "@/features/workflow/stations";
import { applyTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";

interface Command {
  id: string;
  group: string;
  label: string;
  hint?: string;
  icon: LucideIcon;
  /** Extra words that match (synonyms people type). */
  keywords?: string;
  run: () => void;
}

interface Props {
  projectId: string | null;
  projectName: string | null;
  canCreate: boolean;
}

export function CommandPalette(props: Props) {
  const open = useCommandBar((s) => s.open);
  useCommandShortcut();
  return open ? <PaletteDialog {...props} /> : null;
}

function matches(command: Command, words: string[]): boolean {
  const text =
    `${command.label} ${command.group} ${command.hint ?? ""} ${command.keywords ?? ""}`.toLowerCase();
  return words.every((w) => text.includes(w));
}

function PaletteDialog({ projectId, projectName, canCreate }: Props) {
  const setOpen = useCommandBar((s) => s.setOpen);
  const navigate = useNavigate();
  const session = useSession();
  const projects = useProjectSummary(session.org?.id ?? "");
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const listId = useId();
  const titleId = useId();

  // Focus returns where it was when the bar closes.
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    inputRef.current?.focus();
    return () => {
      previous?.focus();
    };
  }, []);

  const commands = useMemo<Command[]>(() => {
    const close = () => {
      setOpen(false);
    };
    const go = (to: string) => () => {
      close();
      void navigate(to);
    };
    const list: Command[] = [];
    if (projectId) {
      for (const view of PROJECT_VIEWS) {
        const info = VIEW_INFO[view];
        const station = stationOfView(view);
        list.push({
          id: `view:${view}`,
          group: projectName ?? "This project",
          label: info.label,
          ...(station ? { hint: station.label } : {}),
          icon: info.icon,
          run: go(projectUrl(projectId, view)),
        });
      }
    }
    list.push(
      { id: "go:home", group: "Go to", label: "Overview", icon: LayoutDashboard, run: go("/") },
      {
        id: "go:projects",
        group: "Go to",
        label: "My Projects",
        icon: FolderKanban,
        run: go("/projects"),
      },
    );
    if (canCreate) {
      list.push({
        id: "go:new",
        group: "Go to",
        label: "Build New Application",
        keywords: "create start project brief",
        icon: PackagePlus,
        run: go("/projects/new"),
      });
    }
    for (const p of (projects.data?.items ?? []).slice(0, 30)) {
      if (p.id === projectId) continue;
      list.push({
        id: `project:${p.id}`,
        group: "Projects",
        label: p.name,
        hint: "Open office",
        icon: FolderOpen,
        run: go(projectUrl(p.id, "office")),
      });
    }
    for (const group of settingsGroups(session.me.user.is_platform_admin)) {
      for (const section of group.sections) {
        list.push({
          id: `settings:${section.to}`,
          group: "Settings",
          label: section.title,
          keywords: section.detail,
          icon: section.icon,
          run: go(section.to),
        });
      }
    }
    list.push({
      id: "settings:all",
      group: "Settings",
      label: "All settings",
      icon: Settings,
      run: go("/settings"),
    });
    const theme = (value: "light" | "dark" | "system") => () => {
      applyTheme(value);
      window.dispatchEvent(new Event("aifp:theme"));
      close();
    };
    list.push(
      { id: "theme:light", group: "Theme", label: "Light theme", icon: Sun, run: theme("light") },
      { id: "theme:dark", group: "Theme", label: "Dark theme", icon: Moon, run: theme("dark") },
      {
        id: "theme:system",
        group: "Theme",
        label: "Match the system theme",
        icon: Monitor,
        run: theme("system"),
      },
    );
    return list;
  }, [projectId, projectName, canCreate, projects.data, session.me, navigate, setOpen]);

  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const results = words.length === 0 ? commands : commands.filter((c) => matches(c, words));
  const current = Math.min(active, Math.max(results.length - 1, 0));

  useEffect(() => {
    listRef.current
      ?.querySelector<HTMLElement>(`[data-index="${String(current)}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [current]);

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((current + 1) % Math.max(results.length, 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((current - 1 + results.length) % Math.max(results.length, 1));
    } else if (event.key === "Enter") {
      event.preventDefault();
      results[current]?.run();
    } else if (event.key === "Escape") {
      event.preventDefault();
      setOpen(false);
    } else if (event.key === "Tab") {
      event.preventDefault(); // focus stays in the bar while it is open
    }
  };

  let lastGroup = "";
  return (
    <div className="fixed inset-0 z-[60] flex items-start justify-center px-3 pt-[12vh] max-sm:pt-3">
      <button
        type="button"
        aria-label="Close the command bar"
        tabIndex={-1}
        className="absolute inset-0 bg-[rgb(21_23_28/0.45)] backdrop-blur-[2px]"
        onClick={() => {
          setOpen(false);
        }}
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="side-panel-in relative flex max-h-[min(70vh,560px)] w-full max-w-xl flex-col overflow-hidden rounded-xl border border-border bg-overlay text-foreground shadow-float max-sm:max-h-[85dvh]"
      >
        <h2 id={titleId} className="sr-only">
          Command bar
        </h2>
        <div className="flex items-center gap-3 border-b border-border px-4">
          <Search aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
          <input
            ref={inputRef}
            role="combobox"
            aria-expanded="true"
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={results[current] ? `${listId}-${String(current)}` : undefined}
            aria-label="Jump to a page, project or setting"
            placeholder="Jump to a page, project or setting…"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActive(0);
            }}
            onKeyDown={onKeyDown}
            className="h-13 min-w-0 flex-1 bg-transparent text-base outline-none placeholder:text-muted-foreground focus-visible:outline-none"
          />
          <kbd className="hidden rounded border border-border px-1.5 py-0.5 text-[11px] text-muted-foreground sm:inline">
            Esc
          </kbd>
        </div>
        <ul
          ref={listRef}
          id={listId}
          role="listbox"
          aria-label="Results"
          className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-2"
        >
          {results.length === 0 ? (
            <li className="px-3 py-8 text-center text-sm text-muted-foreground">
              Nothing matches “{query}”. Try a page name such as Office or Scope.
            </li>
          ) : null}
          {results.map((command, index) => {
            const heading = command.group !== lastGroup ? command.group : null;
            lastGroup = command.group;
            const Icon = command.icon;
            return (
              <li key={command.id} role="presentation">
                {heading ? (
                  <p
                    role="presentation"
                    className="truncate px-3 pt-3 pb-1 text-xs font-medium text-muted-foreground first:pt-1"
                  >
                    {heading}
                  </p>
                ) : null}
                <div
                  id={`${listId}-${String(index)}`}
                  role="option"
                  aria-selected={index === current}
                  data-index={index}
                  className={cn(
                    "flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-sm max-sm:py-3",
                    index === current && "bg-accent-soft text-foreground",
                  )}
                  onMouseMove={() => {
                    if (index !== current) setActive(index);
                  }}
                  onClick={() => {
                    command.run();
                  }}
                >
                  <Icon
                    aria-hidden="true"
                    className={cn(
                      "size-4 shrink-0 text-muted-foreground",
                      index === current && "text-accent",
                    )}
                  />
                  <span className="min-w-0 flex-1 truncate">{command.label}</span>
                  {command.hint ? (
                    <span className="shrink-0 text-xs text-muted-foreground">{command.hint}</span>
                  ) : null}
                  {index === current ? (
                    <CornerDownLeft
                      aria-hidden="true"
                      className="size-3.5 shrink-0 text-muted-foreground"
                    />
                  ) : null}
                </div>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
