/**
 * Which robot is working on a file, from live execution state only: `agent.tool_call` /
 * `task.committed` touches, and running tasks whose `owned_paths` cover the path (file leases,
 * 08 §A7.2). Nothing here is inferred from timing or guessed.
 */
import { useMemo } from "react";

import type { Task } from "@/api/contract";
import type { FileTouch } from "@/features/execution/model";
import { useExecution } from "@/features/execution/store";
import { dirMayMatch, matchesGlob } from "@/features/files/paths";

export type MarkKind = "editing" | "edited" | "committed" | "assigned";

export interface AgentMark {
  role: string;
  kind: MarkKind;
  summary: string | null;
  ts: string | null;
  taskTitle: string | null;
  insertions: number | null;
  deletions: number | null;
}

const ACTIVE = new Set(["running", "retrying", "waiting"]);

function fromTouch(touch: FileTouch, tasks: Record<string, Task>): AgentMark | null {
  if (!touch.role) return null;
  const task = touch.taskId ? tasks[touch.taskId] : undefined;
  const kind: MarkKind =
    touch.kind === "commit" ? "committed" : task && ACTIVE.has(task.status) ? "editing" : "edited";
  return {
    role: touch.role,
    kind,
    summary: touch.summary,
    ts: touch.ts,
    taskTitle: task?.title ?? null,
    insertions: touch.insertions,
    deletions: touch.deletions,
  };
}

function fromTask(task: Task): AgentMark {
  return {
    role: task.role,
    kind: "assigned",
    summary: `Owns this path for “${task.title}”`,
    ts: task.started_at,
    taskTitle: task.title,
    insertions: null,
    deletions: null,
  };
}

export interface AgentMarks {
  file: (path: string) => AgentMark | null;
  dir: (path: string) => AgentMark | null;
  recent: FileTouch[];
}

export function buildMarks(files: FileTouch[], tasks: Record<string, Task>): AgentMarks {
  const byPath = new Map<string, FileTouch>();
  for (const touch of files) if (!byPath.has(touch.path)) byPath.set(touch.path, touch); // newest first
  const running = Object.values(tasks).filter(
    (t) => t.status === "running" && t.owned_paths.length > 0,
  );

  return {
    file(path) {
      const touch = byPath.get(path);
      const mark = touch ? fromTouch(touch, tasks) : null;
      if (mark && mark.kind !== "edited") return mark;
      const owner = running.find((t) => t.owned_paths.some((glob) => matchesGlob(path, glob)));
      return owner ? fromTask(owner) : mark;
    },
    dir(path) {
      const prefix = `${path}/`;
      for (const touch of files) {
        if (touch.path.startsWith(prefix)) {
          const mark = fromTouch(touch, tasks);
          if (mark?.kind === "editing") return mark;
        }
      }
      const owner = running.find((t) => t.owned_paths.some((glob) => dirMayMatch(path, glob)));
      return owner ? fromTask(owner) : null;
    },
    recent: files,
  };
}

export function useAgentMarks(): AgentMarks {
  const files = useExecution((s) => s.files);
  const tasks = useExecution((s) => s.tasks);
  return useMemo(() => buildMarks(files, tasks), [files, tasks]);
}

export function markLabel(kind: MarkKind): string {
  switch (kind) {
    case "editing":
      return "Editing now";
    case "edited":
      return "Edited";
    case "committed":
      return "Committed";
    case "assigned":
      return "Assigned";
    default:
      return kind;
  }
}
