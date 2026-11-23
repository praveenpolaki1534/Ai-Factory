import {
  AlertTriangle,
  Brain,
  CheckCircle2,
  Clock,
  Code2,
  FlaskConical,
  type LucideIcon,
  MessagesSquare,
  Moon,
  ScanSearch,
  Bug,
} from "lucide-react";

import type { Tone } from "@/components/status";
import type { Placement, RobotState } from "@/features/execution/model";
import type { Station } from "@/features/office/layout";

export interface StateLook {
  /** Light / status colour used on the robot chest light and the workstation screen. */
  color: string;
  icon: LucideIcon;
  tone: Tone;
  /** Robots that are doing something right now (highlighted, counted as active). */
  active: boolean;
}

export const STATE_LOOK: Record<RobotState, StateLook> = {
  idle: { color: "#94A3B8", icon: Moon, tone: "idle", active: false },
  working: { color: "#2563EB", icon: Code2, tone: "busy", active: true },
  thinking: { color: "#7C3AED", icon: Brain, tone: "busy", active: true },
  collaborating: { color: "#0EA5E9", icon: MessagesSquare, tone: "busy", active: true },
  reviewing: { color: "#CA8A04", icon: ScanSearch, tone: "busy", active: true },
  testing: { color: "#16A34A", icon: FlaskConical, tone: "busy", active: true },
  debugging: { color: "#EA580C", icon: Bug, tone: "warn", active: true },
  completed: { color: "#16A34A", icon: CheckCircle2, tone: "ok", active: false },
  failed: { color: "#DC2626", icon: AlertTriangle, tone: "fail", active: false },
  waiting: { color: "#F59E0B", icon: Clock, tone: "warn", active: false },
};

export function isActiveState(state: RobotState): boolean {
  return STATE_LOOK[state].active;
}

/**
 * Where a robot stands in the office, from the derived placement only. An agent goes to its
 * department room while it has a task in hand, walks to the meeting room only while the run shows
 * it in a real exchange with another agent (a requested change), and otherwise waits in the hall
 * (queued, waiting on dependencies, finished, failed or not in this run).
 */
export function stationOf(placement: Placement): Station {
  if (placement === "meeting") return "meeting";
  return placement === "desk" ? "desk" : "hall";
}

/**
 * The activity line over a working agent: its own words when they already name a file
 * ("Editing cart.py"), otherwise the words plus the file it last touched ("Running the tests ·
 * cart_test.py"), so every busy agent points at something concrete.
 */
export function doingText(label: string, file: string | null): string {
  const name = file?.split(/[\\/]/).pop() ?? "";
  if (!name || label.includes(name)) return label;
  return `${label} · ${name}`;
}

/** The five states a person scans for at a glance, one badge per robot. */
export type StatusBadgeKind = "working" | "waiting" | "blocked" | "done" | "idle";

export const STATUS_BADGE: Record<RobotState, StatusBadgeKind> = {
  idle: "idle",
  working: "working",
  thinking: "working",
  collaborating: "working",
  reviewing: "working",
  testing: "working",
  debugging: "working",
  completed: "done",
  failed: "blocked",
  waiting: "waiting",
};

export const STATUS_BADGE_LOOK: Record<
  StatusBadgeKind,
  { label: string; className: string; dot: string }
> = {
  working: {
    label: "Working",
    dot: "#2563EB",
    className:
      "border-blue-200 bg-blue-50 text-blue-700 dark:border-blue-800 dark:bg-blue-950 dark:text-blue-200",
  },
  waiting: {
    label: "Waiting",
    dot: "#D97706",
    className:
      "border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200",
  },
  blocked: {
    label: "Blocked",
    dot: "#DC2626",
    className:
      "border-red-200 bg-red-50 text-red-700 dark:border-red-800 dark:bg-red-950 dark:text-red-200",
  },
  done: {
    label: "Done",
    dot: "#16A34A",
    className:
      "border-green-200 bg-green-50 text-green-700 dark:border-green-800 dark:bg-green-950 dark:text-green-200",
  },
  idle: {
    label: "Idle",
    dot: "#94A3B8",
    className:
      "border-slate-200 bg-slate-50 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300",
  },
};
