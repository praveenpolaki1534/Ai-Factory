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
import type { RobotState } from "@/features/execution/model";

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
