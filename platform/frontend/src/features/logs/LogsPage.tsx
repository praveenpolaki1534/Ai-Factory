import { ArrowDownToLine, Copy, Pause, Search } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router";

import { ApiProblem } from "@/api/http";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { type TabItem, Tabs } from "@/components/ui/tabs";
import { tabPanelId } from "@/components/ui/tab-ids";
import { useExecution } from "@/features/execution/store";
import { roleInfo } from "@/features/execution/roles";
import {
  filterRows,
  fromEntry,
  fromLine,
  type LogFilter,
  type LogRow,
  mergeRows,
  rowsToText,
  serviceTabId,
  type TabContext,
  tabsOf,
} from "@/features/logs/log-rows";
import { useLogBackfill, useSandboxes } from "@/features/logs/queries";
import { TerminalPanel } from "@/features/logs/TerminalPanel";
import { VirtualList, type VirtualListHandle } from "@/features/logs/VirtualList";
import { canEditProject, usePreviewState } from "@/features/preview/queries";
import { useProject } from "@/features/projects/queries";
import { formatTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const ROW_HEIGHT = 22;
const TAB_PREFIX = "logs";

/** `/projects/:projectId/logs`: build, test, agent and service output, plus the preview terminal. */
export function LogsPage() {
  const { projectId = "" } = useParams();
  return <LogsView key={projectId} projectId={projectId} />;
}

function useThrottled<T>(value: T, ms: number): T {
  const [shown, setShown] = useState(value);
  const latest = useRef(value);
  useEffect(() => {
    latest.current = value;
  }, [value]);
  useEffect(() => {
    const id = setInterval(() => {
      setShown(latest.current);
    }, ms);
    return () => {
      clearInterval(id);
    };
  }, [ms]);
  return shown;
}

function LogsView({ projectId }: { projectId: string }) {
  const project = useProject(projectId);
  const live = useExecution((s) => s.logs);
  const backfill = useLogBackfill(projectId);
  const sandboxes = useSandboxes(projectId);
  const preview = usePreviewState(projectId);

  const [tab, setTab] = useState("all");
  const [stream, setStream] = useState<LogFilter["stream"]>("all");
  const [query, setQuery] = useState("");
  const [follow, setFollow] = useState(true);
  const [pausedAt, setPausedAt] = useState(0);
  const list = useRef<VirtualListHandle>(null);

  const backfillItems = backfill.query.data?.items;
  const rows = useMemo(
    () => mergeRows((backfillItems ?? []).map(fromLine), live.map(fromEntry)),
    [backfillItems, live],
  );

  const previewSandbox = preview.query.data?.sandbox ?? null;
  const sandboxItems = sandboxes.query.data?.items;
  const context = useMemo<TabContext>(() => {
    const kinds = new Map<string, string>();
    for (const s of sandboxItems ?? []) kinds.set(s.id, s.kind);
    // The sandbox has no id until a worker has provisioned it.
    if (previewSandbox?.id) kinds.set(previewSandbox.id, "preview");
    return { sandboxKinds: kinds };
  }, [sandboxItems, previewSandbox]);

  const sessionServices = preview.query.data?.sessions.map((s) => s.service_name);
  const { counts, services } = useMemo(() => {
    const tally = new Map<string, number>();
    const names = new Set(sessionServices ?? []);
    for (const row of rows) {
      if (row.service) names.add(row.service);
      for (const id of tabsOf(row, context)) tally.set(id, (tally.get(id) ?? 0) + 1);
    }
    return { counts: tally, services: [...names].sort() };
  }, [rows, context, sessionServices]);

  const tabs: TabItem<string>[] = [
    { id: "all", label: "All" },
    { id: "agents", label: "Agents" },
    { id: "run", label: "Run" },
    { id: "build", label: "Build & install" },
    { id: "tests", label: "Tests & gates" },
    ...(previewSandbox || (counts.get("preview") ?? 0) > 0
      ? [{ id: "preview", label: "Preview" }]
      : []),
    ...services.map((name) => ({
      id: serviceTabId(name),
      label: <span className="capitalize">{name}</span>,
    })),
    { id: "terminal", label: "Terminal" },
  ].map((item) =>
    item.id === "terminal"
      ? item
      : {
          ...item,
          badge: (
            <span className="tabular rounded bg-ide-raised px-1.5 text-[11px] text-ide-muted">
              {counts.get(item.id) ?? 0}
            </span>
          ),
        },
  );
  const activeTab = tabs.some((t) => t.id === tab) ? tab : "all";

  const filtered = useMemo(
    () => filterRows(rows, { tab: activeTab, stream, query }, context),
    [rows, activeTab, stream, query, context],
  );

  useEffect(() => {
    if (follow) list.current?.scrollToEnd();
  }, [filtered.length, follow]);

  const newLines = follow ? 0 : Math.max(0, filtered.length - pausedAt);
  const announced = useThrottled(newLines, 5000);

  const pause = () => {
    setFollow(false);
    setPausedAt(filtered.length);
  };
  const resume = () => {
    setFollow(true);
    list.current?.scrollToEnd();
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-ide-bg text-ide-foreground">
      <Tabs
        items={tabs}
        value={activeTab}
        onChange={setTab}
        label="Log source"
        tone="ide"
        idPrefix={TAB_PREFIX}
        className="shrink-0 px-2"
      />
      <div
        role="tabpanel"
        id={tabPanelId(TAB_PREFIX, activeTab)}
        aria-labelledby={`${TAB_PREFIX}-tab-${activeTab}`}
        className="flex min-h-0 flex-1 flex-col"
      >
        {activeTab === "terminal" ? (
          <TerminalPanel projectId={projectId} canEdit={canEditProject(project.data?.my_role)} />
        ) : (
          <>
            <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-ide-border px-3 py-2">
              <label className="relative min-w-40 flex-1 sm:max-w-80">
                <span className="sr-only">Search log lines</span>
                <Search
                  aria-hidden="true"
                  className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-ide-muted"
                />
                <input
                  type="search"
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                  }}
                  placeholder="Search lines"
                  className="h-8 w-full rounded-md border border-ide-border bg-ide-panel pr-2 pl-7 text-sm text-ide-foreground outline-none max-sm:h-10 max-sm:text-base pointer-coarse:h-10 placeholder:text-ide-muted focus-visible:ring-2 focus-visible:ring-ide-accent"
                />
              </label>
              <label className="flex items-center gap-1.5 text-xs text-ide-muted">
                Stream
                <select
                  value={stream}
                  onChange={(e) => {
                    setStream(e.target.value as LogFilter["stream"]);
                  }}
                  className="h-8 rounded-md border border-ide-border bg-ide-panel px-2 text-sm text-ide-foreground max-sm:h-10 pointer-coarse:h-10"
                >
                  <option value="all">All</option>
                  <option value="stdout">stdout</option>
                  <option value="stderr">stderr</option>
                </select>
              </label>
              <div className="ml-auto flex items-center gap-1.5">
                <span className="tabular text-xs text-ide-muted">
                  {filtered.length.toLocaleString()} lines
                </span>
                <span className="sr-only" aria-live="polite">
                  {announced > 0 ? `${String(announced)} new log lines` : ""}
                </span>
                {follow ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={pause}
                    className="text-ide-foreground hover:bg-ide-raised"
                  >
                    <Pause aria-hidden="true" className="size-4" /> Pause scrolling
                  </Button>
                ) : (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={resume}
                    className="text-ide-accent hover:bg-ide-raised"
                  >
                    <ArrowDownToLine aria-hidden="true" className="size-4" />
                    {newLines > 0 ? `Jump to latest (${String(newLines)} new)` : "Follow output"}
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={filtered.length === 0}
                  className="text-ide-foreground hover:bg-ide-raised"
                  onClick={() => {
                    void navigator.clipboard.writeText(rowsToText(filtered)).then(
                      () => {
                        toast.ok(`Copied ${String(filtered.length)} lines`);
                      },
                      (error: unknown) => {
                        toast.error("Could not copy the lines", error);
                      },
                    );
                  }}
                >
                  <Copy aria-hidden="true" className="size-4" /> Copy
                </Button>
              </div>
            </div>
            <SourceNotes
              backfillMissing={backfill.available === "missing"}
              backfillError={backfill.query.error}
            />
            {filtered.length === 0 ? (
              <div className="flex flex-1 items-center justify-center p-6 text-center text-sm text-ide-muted">
                {rows.length === 0
                  ? "No log lines yet. Install, build, test and agent output streams here while a run is active."
                  : "No lines match this filter."}
              </div>
            ) : (
              <VirtualList
                ref={list}
                items={filtered}
                rowHeight={ROW_HEIGHT}
                label="Log lines"
                className="ide-scroll min-h-0 flex-1"
                getKey={(row) => row.key}
                renderRow={(row) => <LogLineRow row={row} />}
                onAtEndChange={(atEnd) => {
                  if (atEnd && !follow) setFollow(true);
                  else if (!atEnd && follow) pause();
                }}
              />
            )}
          </>
        )}
      </div>
    </div>
  );
}

function SourceNotes({
  backfillMissing,
  backfillError,
}: {
  backfillMissing: boolean;
  backfillError: unknown;
}) {
  if (backfillMissing) {
    return (
      <p className="shrink-0 border-b border-ide-border px-3 py-1.5 text-xs text-ide-muted">
        Showing live lines only. Older lines arrive in P3 with{" "}
        <code className="font-mono">GET /api/v1/projects/{"{project_id}"}/logs</code>.
      </p>
    );
  }
  if (backfillError) {
    const detail =
      backfillError instanceof ApiProblem
        ? (backfillError.problem?.detail ?? backfillError.message)
        : backfillError instanceof Error
          ? backfillError.message
          : "Request failed.";
    return (
      <p
        role="alert"
        className="shrink-0 border-b border-ide-border px-3 py-1.5 text-xs text-red-300"
      >
        Older lines could not be loaded: {detail}
      </p>
    );
  }
  return null;
}

function LogLineRow({ row }: { row: LogRow }) {
  const stderr = row.stream === "stderr";
  const role = row.role ? roleInfo(row.role) : null;
  return (
    <div
      className={cn(
        "flex h-full items-center gap-2 px-3 font-mono text-xs whitespace-pre",
        stderr ? "bg-red-950/40 text-red-200" : "text-ide-foreground",
      )}
    >
      <span className="tabular shrink-0 text-ide-muted">{formatTime(row.ts)}</span>
      {stderr ? (
        <span className="shrink-0 text-[10px] font-semibold text-red-300">stderr</span>
      ) : null}
      {role ? (
        <span
          className="flex shrink-0 items-center gap-1 text-[11px] text-ide-muted"
          title={role.name}
        >
          <span
            aria-hidden="true"
            className="size-1.5 rounded-full"
            style={{ backgroundColor: role.accent }}
          />
          {role.name}
        </span>
      ) : (
        <span className="shrink-0 text-[11px] text-ide-muted">{row.service ?? row.source}</span>
      )}
      <span className="min-w-0 truncate" title={row.text}>
        {row.text}
      </span>
    </div>
  );
}
