import { Bell } from "lucide-react";
import { useMemo, useState } from "react";
import { useStore } from "zustand";

import { StatusBadge } from "@/components/status";
import { Popover } from "@/components/ui/popover";
import type { TimelineEntry } from "@/features/execution/model";
import { createExecutionStore, useExecutionStore } from "@/features/execution/store";
import { formatRelative } from "@/lib/format";

const SEEN_KEY = "aifp.notifications.seen.";
const NOTIFY_TYPES = new Set([
  "run.status_changed",
  "run.completed",
  "approval.requested",
  "question.asked",
  "budget.warning",
  "budget.exhausted",
  "gate.completed",
  "test.run_completed",
  "preview.runtime_error",
  "export.status_changed",
]);

function readSeen(projectId: string): string {
  try {
    return window.localStorage.getItem(SEEN_KEY + projectId) ?? "";
  } catch {
    return "";
  }
}

function writeSeen(projectId: string, id: string) {
  try {
    window.localStorage.setItem(SEEN_KEY + projectId, id);
  } catch {
    // unread count resets on reload
  }
}

function isNotable(entry: TimelineEntry): boolean {
  if (!NOTIFY_TYPES.has(entry.type)) return false;
  // Passing gates and tests are routine; failures and decisions need attention.
  if (entry.type === "gate.completed" || entry.type === "test.run_completed")
    return entry.tone === "fail";
  return true;
}

function compareIds(a: string, b: string): number {
  const na = Number(a);
  const nb = Number(b);
  if (Number.isFinite(na) && Number.isFinite(nb)) return na - nb;
  return a.localeCompare(b);
}

const FALLBACK_STORE = createExecutionStore("");

/** Run outcomes, approvals, budget and failures from the project's event stream. */
export function NotificationCenter() {
  const contextStore = useExecutionStore();
  const store = contextStore ?? FALLBACK_STORE;
  const projectId = useStore(store, (s) => s.projectId);
  const timeline = useStore(store, (s) => s.timeline);
  const [seen, setSeen] = useState(() => (projectId ? readSeen(projectId) : ""));

  const items = useMemo(() => timeline.filter(isNotable).slice(-30).reverse(), [timeline]);
  const unread = items.filter((i) => !seen || compareIds(i.id, seen) > 0).length;

  return (
    <Popover
      label="Notifications"
      className="w-96"
      trigger={(props) => (
        <button
          {...props}
          type="button"
          aria-label={unread > 0 ? `Notifications, ${String(unread)} unread` : "Notifications"}
          className="relative rounded-md p-2 text-muted-foreground hover:bg-muted hover:text-foreground max-sm:p-3 pointer-coarse:p-3"
          onClick={() => {
            props.onClick();
            const newest = items[0];
            if (projectId && newest) {
              writeSeen(projectId, newest.id);
              setSeen(newest.id);
            }
          }}
        >
          <Bell aria-hidden="true" className="size-[18px]" />
          {unread > 0 ? (
            <span className="tabular absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-danger-fill px-1 text-[10px] font-semibold text-white">
              {unread > 9 ? "9+" : unread}
            </span>
          ) : null}
        </button>
      )}
    >
      {() => (
        <div className="max-h-[28rem] overflow-y-auto">
          <p className="border-b border-border px-4 py-3 text-sm font-medium">Notifications</p>
          {!contextStore ? (
            <p className="px-4 py-6 text-sm text-muted-foreground">
              Open a project to see its run results, approvals and budget alerts.
            </p>
          ) : items.length === 0 ? (
            <p className="px-4 py-6 text-sm text-muted-foreground">
              Nothing needs your attention. Run results, approvals and failures show up here.
            </p>
          ) : (
            <ul className="divide-y divide-border">
              {items.map((item) => (
                <li key={item.id} className="flex items-start gap-3 px-4 py-3 text-sm">
                  <StatusBadge
                    tone={item.tone}
                    label={
                      item.tone === "fail"
                        ? "Failed"
                        : item.tone === "warn"
                          ? "Attention"
                          : item.tone === "ok"
                            ? "Done"
                            : "Info"
                    }
                  />
                  <div className="min-w-0 flex-1">
                    <p className="break-words">{item.text}</p>
                    <p className="text-xs text-muted-foreground">{formatRelative(item.ts)}</p>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Popover>
  );
}
