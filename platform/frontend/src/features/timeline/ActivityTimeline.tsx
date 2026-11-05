import { useMemo, useState } from "react";

import type { Tone } from "@/components/status";
import { VirtualList } from "@/components/VirtualList";
import { Select } from "@/components/ui/field";
import { RobotAvatar } from "@/features/agents/RobotAvatar";
import type { TimelineEntry } from "@/features/execution/model";
import { roleInfo } from "@/features/execution/roles";
import { useExecution } from "@/features/execution/store";
import { useOfficeUi } from "@/features/office/office-ui";
import { formatTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const TONE_LABEL: Record<Tone, string> = {
  ok: "Done",
  busy: "In progress",
  warn: "Attention",
  fail: "Failed",
  idle: "Info",
};

const DOT: Record<Tone, string> = {
  ok: "bg-success-fill",
  busy: "bg-accent",
  warn: "bg-warning-fill",
  fail: "bg-danger-fill",
  idle: "bg-muted-foreground/50",
};

const ROW = 68;

/** Live run events (SSE), newest first, filterable by agent and status. */
export function ActivityTimeline({ className }: { className?: string }) {
  const timeline = useExecution((s) => s.timeline);
  const source = useExecution((s) => s.source);
  const connection = useExecution((s) => s.connection);
  const select = useOfficeUi((s) => s.select);
  const [role, setRole] = useState("all");
  const [tone, setTone] = useState<Tone | "all">("all");

  const roles = useMemo(
    () => [...new Set(timeline.map((e) => e.role).filter((r): r is string => r !== null))],
    [timeline],
  );
  const items = useMemo(() => {
    const filtered = timeline.filter(
      (e) => (role === "all" || e.role === role) && (tone === "all" || e.tone === tone),
    );
    return filtered.slice().reverse();
  }, [timeline, role, tone]);

  return (
    <section aria-label="Activity timeline" className={cn("flex min-h-0 flex-col", className)}>
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2">
        <h2 className="mr-auto text-sm font-semibold">Activity</h2>
        <Select
          aria-label="Filter by agent"
          className="h-8 w-auto max-w-40 py-0 text-xs"
          value={role}
          onChange={(e) => {
            setRole(e.target.value);
          }}
        >
          <option value="all">All agents</option>
          {roles.map((r) => (
            <option key={r} value={r}>
              {roleInfo(r).name}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Filter by status"
          className="h-8 w-auto py-0 text-xs"
          value={tone}
          onChange={(e) => {
            setTone(e.target.value as Tone | "all");
          }}
        >
          <option value="all">All statuses</option>
          <option value="busy">In progress</option>
          <option value="ok">Done</option>
          <option value="warn">Attention</option>
          <option value="fail">Failed</option>
          <option value="idle">Info</option>
        </Select>
      </div>
      <VirtualList
        label="Run events"
        className="min-h-0 flex-1"
        items={items}
        rowHeight={ROW}
        getKey={(e) => e.id}
        empty={
          <p className="px-4 py-8 text-center text-sm text-muted-foreground">
            {timeline.length > 0
              ? "No events match these filters."
              : source === "demo"
                ? "The replay has not started yet."
                : connection === "open"
                  ? "Waiting for the first event. Start Factory to put the agents to work."
                  : "Events appear here as soon as the live connection opens."}
          </p>
        }
        renderRow={(entry) => (
          <Row
            entry={entry}
            onSelect={() => {
              if (entry.role) select(entry.role);
            }}
          />
        )}
      />
    </section>
  );
}

function Row({ entry, onSelect }: { entry: TimelineEntry; onSelect: () => void }) {
  return (
    <button
      type="button"
      onClick={onSelect}
      disabled={!entry.role}
      aria-label={`${entry.text}. ${TONE_LABEL[entry.tone]}, ${formatTime(entry.ts)}`}
      className="flex h-full w-full items-start gap-2.5 border-b border-border/60 px-3 py-2 text-left hover:bg-muted/60 disabled:cursor-default disabled:hover:bg-transparent"
    >
      {entry.role ? (
        <RobotAvatar role={entry.role} size={28} />
      ) : (
        <span className="size-7 shrink-0" />
      )}
      <span className="min-w-0 flex-1">
        <span className="line-clamp-2 text-sm leading-snug">{entry.text}</span>
        <span className="mt-0.5 flex min-w-0 items-center gap-2 overflow-hidden text-[11px] whitespace-nowrap text-muted-foreground">
          <time dateTime={entry.ts} className="tabular">
            {formatTime(entry.ts)}
          </time>
          {entry.role ? <span className="truncate">{roleInfo(entry.role).name}</span> : null}
          {entry.taskKey ? <span className="truncate font-mono">{entry.taskKey}</span> : null}
        </span>
      </span>
      <span className="flex shrink-0 items-center gap-1.5 pt-1 text-[11px] text-muted-foreground">
        <span aria-hidden="true" className={cn("size-2 rounded-full", DOT[entry.tone])} />
        {TONE_LABEL[entry.tone]}
      </span>
    </button>
  );
}
