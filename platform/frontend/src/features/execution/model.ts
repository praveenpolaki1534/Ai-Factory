/** Client-side execution state for one project, built from REST snapshots plus SSE events. */
import type { Run, Task } from "@/api/contract";

/** What a robot is doing. Derived from task status and agent events, never set directly. */
export type RobotState =
  | "idle"
  | "working"
  | "thinking"
  | "collaborating"
  | "reviewing"
  | "testing"
  | "debugging"
  | "completed"
  | "failed"
  | "waiting";

/** Where a robot stands: the shared lounge, its own workstation, or the meeting room. */
export type Placement = "lounge" | "desk" | "meeting";

export type Tone = "ok" | "warn" | "fail" | "busy" | "idle";

export interface Usage {
  input: number;
  output: number;
  cacheRead: number;
  cacheWrite: number;
  costUsd: number;
  calls: number;
}

export const ZERO_USAGE: Usage = {
  input: 0,
  output: 0,
  cacheRead: 0,
  cacheWrite: 0,
  costUsd: 0,
  calls: 0,
};

export interface ToolCall {
  tool: string;
  summary: string;
  status: string;
  ts: string;
  durationMs: number | null;
}

export interface ExecutionInfo {
  id: string;
  taskId: string | null;
  role: string;
  attempt: number | null;
  model: string | null;
  provider: string | null;
  tier: string | null;
  effort: string | null;
  escalated: boolean;
  status: string;
  startedAt: string;
  completedAt: string | null;
  turns: number;
  toolTurns: number;
  lastTool: ToolCall | null;
  lastMessage: { kind: string; preview: string; ts: string } | null;
  usage: Usage;
  errorCode: string | null;
}

export interface FileTouch {
  key: string;
  path: string;
  role: string | null;
  taskId: string | null;
  ts: string;
  kind: "edit" | "commit";
  summary: string;
  insertions: number | null;
  deletions: number | null;
}

export interface TimelineEntry {
  id: string;
  ts: string;
  type: string;
  role: string | null;
  taskId: string | null;
  taskKey: string | null;
  text: string;
  tone: Tone;
}

export interface ActivityItem {
  id: string;
  ts: string;
  text: string;
  tone: Tone;
  kind: "status" | "tool" | "message" | "usage" | "agent";
}

export interface LogEntry {
  key: string;
  ts: string;
  source: string;
  sandboxId: string | null;
  execId: string | null;
  stream: string;
  seq: number;
  text: string;
  taskId: string | null;
  role: string | null;
  /** The gate whose command printed the line, when it was a gate (13 §2.19). */
  gateType: string | null;
}

export interface GateState {
  gateType: string;
  status: string;
  blocking: boolean | null;
  blockers: number | null;
  ts: string;
}

export interface TestState {
  id: string;
  suite: string;
  framework: string | null;
  status: string;
  total: number | null;
  failed: number | null;
  coverage: number | null;
  ts: string;
}

export interface PreviewServiceState {
  id: string;
  service: string;
  status: string;
  ts: string;
  lastError: string | null;
}

export interface ApprovalState {
  id: string;
  kind: string;
  title: string;
  status: string;
  requiredRole: string | null;
  ts: string;
}

export interface BudgetSignal {
  level: "warning" | "exhausted";
  pct: number | null;
  spentUsd: string | null;
  limitUsd: string | null;
  scope: string | null;
  ts: string;
}

export interface AgentView {
  role: string;
  robot: RobotState;
  placement: Placement;
  /** Short status text shown above the robot ("Working", "Queued", "Retrying 2/3"). */
  label: string;
  taskId: string | null;
  totals: { total: number; completed: number; failed: number; running: number; open: number };
  /** Completed share of the role's countable tasks, 0–1; null when the role has none. */
  progress: number | null;
  executionId: string | null;
  activity: string | null;
  file: string | null;
  /** When the current robot state began (event time), for transition effects. */
  since: string | null;
}

export interface ExecutionState {
  projectId: string;
  run: Run | null;
  tasks: Record<string, Task>;
  taskChangedAt: Record<string, string>;
  executions: Record<string, ExecutionInfo>;
  executionByTask: Record<string, string>;
  executionByRole: Record<string, string>;
  roleUsage: Record<string, Usage>;
  files: FileTouch[];
  timeline: TimelineEntry[];
  activity: Record<string, ActivityItem[]>;
  logs: LogEntry[];
  gates: Record<string, GateState>;
  tests: Record<string, TestState>;
  previews: Record<string, PreviewServiceState>;
  approvals: Record<string, ApprovalState>;
  budget: BudgetSignal | null;
  agents: Record<string, AgentView>;
  lastEventId: string | null;
  /** Set when an event referenced data the client does not have yet; the feed refetches REST. */
  needsRefetch: boolean;
  /**
   * Bumped when an event changes data that a REST view shows (requirements, approvals and
   * questions, documents, architecture). Views refetch when their counter moves.
   */
  revisions: Revisions;
}

export interface Revisions {
  requirements: number;
  inbox: number;
  documents: number;
  architecture: number;
  budget: number;
}

export const NO_REVISIONS: Revisions = {
  requirements: 0,
  inbox: 0,
  documents: 0,
  architecture: 0,
  budget: 0,
};

export const LIMITS = {
  timeline: 2000,
  activityPerRole: 200,
  logs: 5000,
  files: 400,
} as const;
