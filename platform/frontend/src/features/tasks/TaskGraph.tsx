import { useMemo } from "react";

import type { PlanEdge, Task } from "@/api/contract";
import { roleInfo } from "@/features/execution/roles";
import { H, layoutGraph, STATUS_FILL, W } from "@/features/tasks/graph-layout";
import { cn } from "@/lib/utils";

interface Props {
  tasks: Task[];
  edges: readonly PlanEdge[];
  selected: string | null;
  onSelect: (taskId: string) => void;
}

export function TaskGraph({ tasks, edges, selected, onSelect }: Props) {
  const { nodes, width, height } = useMemo(() => layoutGraph(tasks, edges), [tasks, edges]);
  const position = new Map(nodes.map((n) => [n.task.id, n]));
  return (
    <div className="overflow-auto rounded-lg border border-border bg-card">
      <svg width={width} height={height} role="group" aria-label="Task dependency graph">
        <defs>
          <marker
            id="arrow"
            viewBox="0 0 8 8"
            refX="7"
            refY="4"
            markerWidth="7"
            markerHeight="7"
            orient="auto"
          >
            <path d="M0 0 8 4 0 8z" className="fill-muted-foreground/60" />
          </marker>
        </defs>
        {edges.map((e) => {
          const a = position.get(e.from);
          const b = position.get(e.to);
          if (!a || !b) return null;
          const x1 = a.x + W;
          const y1 = a.y + H / 2;
          const x2 = b.x;
          const y2 = b.y + H / 2;
          const mid = (x1 + x2) / 2;
          const live =
            a.task.status === "completed" &&
            (b.task.status === "running" || b.task.status === "ready");
          return (
            <path
              key={`${e.from}-${e.to}`}
              d={`M${String(x1)} ${String(y1)} C${String(mid)} ${String(y1)} ${String(mid)} ${String(y2)} ${String(x2 - 2)} ${String(y2)}`}
              fill="none"
              strokeWidth={live ? 2 : 1.2}
              markerEnd="url(#arrow)"
              strokeDasharray={e.kind === "hard" ? undefined : "4 3"}
              className={cn(live ? "flow-dash stroke-accent" : "stroke-muted-foreground/40")}
            />
          );
        })}
        {nodes.map(({ task, x, y }) => {
          const info = roleInfo(task.role);
          const isSelected = selected === task.id;
          return (
            <g
              key={task.id}
              transform={`translate(${String(x)} ${String(y)})`}
              role="button"
              tabIndex={0}
              aria-label={`${task.title}, ${info.name}, ${task.status}`}
              aria-pressed={isSelected}
              onClick={() => {
                onSelect(task.id);
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  onSelect(task.id);
                }
              }}
              className="cursor-pointer outline-none [&:focus-visible>rect:first-child]:stroke-[#2563EB]"
            >
              <rect
                width={W}
                height={H}
                rx={8}
                className={cn("fill-card", isSelected ? "stroke-accent" : "stroke-border")}
                strokeWidth={isSelected ? 2 : 1}
              />
              <rect
                width={4}
                height={H - 16}
                x={0}
                y={8}
                rx={2}
                fill={STATUS_FILL[task.status] ?? "#94A3B8"}
              />
              <text x={14} y={21} className="fill-foreground text-[12px] font-medium">
                {task.title.length > 28 ? `${task.title.slice(0, 27)}…` : task.title}
              </text>
              <text x={14} y={39} className="fill-muted-foreground text-[11px]">
                {info.name} · {task.status.replace(/_/g, " ")}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
