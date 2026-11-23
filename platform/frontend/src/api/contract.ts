/**
 * Hand-written types for API resources that are not in `schema.gen.ts` yet.
 *
 * The backend is built in parallel with this UI. Runs and tasks mirror `aifp/api/v1/runs.py`
 * exactly; the rest follow 13 §2 (API specification). When an endpoint lands in the backend's
 * OpenAPI document, regenerate `schema.gen.ts` (`npm run gen:api`) and move its callers to the
 * generated types. Clients must tolerate unknown enum values (13 §1.1), so every mapping over
 * these unions has a default branch.
 */
import type { components } from "@/api/schema.gen";

type Schemas = components["schemas"];

// ---------------------------------------------------------------- runs and tasks (runs.py)

export type RunStatus =
  | "queued"
  | "running"
  | "paused"
  | "waiting_approval"
  | "budget_exhausted"
  | "completed"
  | "failed"
  | "cancelled";

export type TaskStatus =
  | "pending"
  | "ready"
  | "running"
  | "waiting"
  | "retrying"
  | "completed"
  | "failed"
  | "blocked"
  | "cancelled"
  | "skipped";

export type RunPhase =
  | "analyzing"
  | "planning"
  | "architecture_ready"
  | "developing"
  | "integrating"
  | "testing"
  | "debugging"
  | "reviewing";

/** A run's plan-time cost estimate: a range from the organization's past task costs. */
export interface RunEstimate {
  p25_usd: string;
  p50_usd: string;
  p75_usd: string;
  /** `history`: the organization's finished tasks; `defaults`: too few of them yet. */
  basis: "history" | "defaults";
  tasks: number;
  samples: number;
}

/** An active run's remaining-to-completion figure (07 §11.4). */
export interface RunForecast {
  p25_usd: string;
  p50_usd: string;
  p75_usd: string;
  remaining_tasks: number;
  /** `plan`: per task from the plan's estimate; `run`: the run's own average so far. */
  basis: "plan" | "run";
}

export interface Run {
  id: string;
  project_id: string;
  run_no: number;
  kind: string;
  status: RunStatus;
  phase: string | null;
  /** The scope phase a phase build builds (1 is the MVP); absent or null for other runs. */
  release?: number | null;
  failure_reason: string | null;
  cancel_reason: string | null;
  trigger: string;
  requested_by: string | null;
  plan_version: number;
  git_branch: string | null;
  parent_run_id: string | null;
  cancel_requested_at: string | null;
  pause_requested_at: string | null;
  pause_mode: string | null;
  /** Why a paused run stopped: `user`, `budget`, `call_limit`, `role_token_limit`, `provider_quota`. */
  paused_reason?: string | null;
  /** What the plan was expected to cost when it was made (07 §11.4); absent before planning. */
  estimate?: RunEstimate | null;
  /** Where an active run is heading: its spend plus its unfinished tasks' expected cost. */
  forecast?: RunForecast | null;
  /** What the run has spent, and its own cap when it has one. */
  budget?: { limit_usd: string | null; spent_usd: string; inherits_from: "run" | "project" };
  summary: RunSummary;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

/** What a checkpoint's browser tests proved, story by story: built is not verified. */
export interface StoryProof {
  verified?: string[];
  failing?: string[];
  /** Why no story test ran, when none did. */
  not_run?: string;
}

export interface RunCheckpointState {
  status?: string;
  commit?: string;
  stories?: StoryProof;
}

/** `summary` is free-form until the orchestrator fills it (13 §2.0 Run.summary). */
export interface RunSummary {
  /** Task counts, written by the orchestrator each tick (`tick.py`). */
  tasks?: {
    total?: number;
    by_status?: Partial<Record<TaskStatus, number>>;
    /** Waiting tasks that need a person: a question or an approval in the Inbox. */
    waiting_for_person?: number;
  };
  gates?: { pass?: number; fail?: number };
  /** Each gated checkpoint's state by name (`checkpoints.py`); `final` decides the run. */
  checkpoints?: Record<string, RunCheckpointState>;
  /** The deterministic review of the plan; read defensively (`features/office/plan-review.ts`). */
  plan_review?: unknown;
  cost_usd?: string;
  tokens?: number;
  duration_s?: number;
  [key: string]: unknown;
}

export interface Task {
  id: string;
  run_id: string;
  key: string;
  role: string;
  task_type: string;
  title: string;
  status: TaskStatus;
  wait_reason: string | null;
  blocked_reason: string | null;
  priority: number;
  critical_path: number;
  owned_paths: string[];
  gates: string[];
  requirement_keys: string[];
  is_mandatory: boolean;
  attempt_count: number;
  max_attempts: number;
  retry_at: string | null;
  inserted_cause: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface TaskDetail extends Task {
  spec: Record<string, unknown>;
  read_paths: string[];
  condition: Record<string, unknown> | null;
  estimate: { complexity?: string; tokens?: number } | null;
  tier_hint: string | null;
  infra_retry_count: number;
  base_commit: string | null;
  merged_commit: string | null;
  last_error: { code?: string; message?: string; [key: string]: unknown } | null;
  depends_on: string[];
  attempts: Record<string, unknown>[];
}

export interface RunList {
  items: Run[];
}

export interface TaskList {
  run_id: string | null;
  items: Task[];
}

export interface PlanEdge {
  from: string;
  to: string;
  kind: string;
}

export interface Plan {
  plan_version: number;
  nodes: Task[];
  edges: PlanEdge[];
  checkpoints: Record<string, unknown>[];
  notes: string[];
}

// ---------------------------------------------------------------- agents (13 §2.12)

// Served since P4 slice 20: generated from the backend (`agents.py`).
export type AgentRow = Schemas["AgentRowOut"];
export type AgentExecution = Schemas["AgentExecutionOut"];
export type AgentMessage = Schemas["AgentMessageOut"];

export interface Paged<T> {
  items: T[];
  next_cursor: string | null;
}

// ---------------------------------------------------------------- files (13 §2.15)

export interface FileFlags {
  generated?: boolean;
  modified?: boolean;
  added?: boolean;
  deleted?: boolean;
}

/** A tree entry as served (`FileEntryOut`); `flags` comes from the status endpoint, not the tree. */
export type FileEntry = Schemas["FileEntryOut"] & { flags?: FileFlags };

// Served since P4 slice 27 where the api can read workspaces (`files.py`).
export type FileTree = Schemas["FileTreeOut"];
export type FileContent = Schemas["FileContentOut"];

export interface DiffLine {
  op: "+" | "-" | " ";
  text: string;
}

export interface DiffHunk {
  old_start: number;
  old_lines: number;
  new_start: number;
  new_lines: number;
  lines: DiffLine[];
}

export interface DiffFile {
  path: string;
  status: string;
  old_path: string | null;
  additions: number;
  deletions: number;
  binary: boolean;
  hunks: DiffHunk[];
}

export interface Diff {
  from: { ref: string; commit_sha: string };
  to: { ref: string; commit_sha: string };
  stats: { files_changed: number; insertions: number; deletions: number };
  files: DiffFile[];
  truncated: boolean;
}

export type SearchHit = Schemas["SearchHitOut"];
export type FileSearch = Schemas["SearchOut"];
export type FileStatus = Schemas["FileStatusOut"];

export type Commit = Schemas["CommitOut"];

// ---------------------------------------------------------------- versions and export (13 §2.16, §2.23)

// Served since P4 slice 37: generated from the backend (`versions.py`).
export type Version = Schemas["VersionOut"];
export type VersionCompare = Schemas["VersionCompareOut"];

// Served since P4 slice 21: generated from the backend (`exports.py`).
export type ExportJob = Schemas["ExportOut"];

// ---------------------------------------------------------------- preview, sandboxes, logs (13 §2.18, §2.19)

// Served since P4 slice 44: generated from the backend (`preview.py`).
export type PreviewSession = Schemas["PreviewSessionOut"];
export type PreviewState = Schemas["PreviewOut"];

// Served since P4 slice 39: generated from the backend (`logs.py`).
export type Sandbox = Schemas["SandboxOut"];
export type LogLine = Schemas["LogLineOut"];
export type LogPage = Schemas["LogPageOut"];

// ---------------------------------------------------------------- tests and gates (13 §2.20)

// Served since P4 slice 19: generated from the backend (`quality.py`).
export type TestRun = Schemas["TestRunOut"];
export type TestResult = Schemas["TestResultOut"];
export type GateResult = Schemas["GateOut"];
export type GateDetail = Schemas["GateDetailOut"];

// ---------------------------------------------------------------- approvals, architecture (13 §2.13, §2.14)

export interface Approval {
  id: string;
  run_id: string | null;
  task_id: string | null;
  kind: string;
  status: string;
  title: string;
  required_role: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface Architecture {
  id: string;
  version: number;
  status: string;
  markdown: string | null;
  markdown_url?: string | null;
  created_at: string;
}

export interface ModuleRow {
  key: string;
  name: string;
  paths: string[];
  owner_role: string;
  status: string;
}

// ---------------------------------------------------------------- SSE envelope (13 §3.2)

export interface EventEnvelope {
  /** `run_events.id`; numeric string, monotonic per server. */
  id: string;
  type: string;
  ts: string;
  project_id: string;
  run_id: string | null;
  task_id: string | null;
  data: Record<string, unknown>;
}

/** Every named event the workspace listens to (13 §3.3). EventSource needs one listener per name. */
export const EVENT_TYPES = [
  "project.status_changed",
  "project.updated",
  "project.checkpoint_created",
  "document.uploaded",
  "document.status_changed",
  "document.ingested",
  "document.chunk_released",
  "run.created",
  "run.status_changed",
  "run.phase_changed",
  "run.plan_ready",
  "run.cancel_requested",
  "run.pause_requested",
  "run.completed",
  "run.analysis_ready",
  "run.baseline_started",
  "run.baseline_recorded",
  "run.triage_requested",
  "run.triaged",
  "run.replanned",
  "run.clock_paused",
  "task.created",
  "task.status_changed",
  "task.committed",
  "task.lease_lost",
  "agent.started",
  "agent.step",
  "agent.tool_call",
  "agent.message",
  "agent.completed",
  "agent.interrupted",
  "llm.usage",
  "gate.started",
  "gate.completed",
  "test.run_started",
  "test.run_completed",
  "sandbox.status_changed",
  "preview.status_changed",
  "preview.runtime_error",
  "log.lines",
  "approval.requested",
  "approval.decided",
  "question.asked",
  "question.answered",
  "question.expired",
  "requirement.created",
  "requirement.updated",
  "architecture.recorded",
  "budget.warning",
  "budget.exhausted",
  "export.status_changed",
] as const;

// ---------------------------------------------------------------- org dashboard (13 §2.4)

// Served since P4 slice 26: generated from the backend (`usage.py`). `tokens` and `cost` are null
// without org:view_costs; a rate with no data has `value: null`.
export type OrgDashboard = Schemas["OrgDashboardOut"];

// ---------------------------------------------------------------- sources and migration (13 §2.8, §2.17)

// Served since P4 slice 41: generated from the backend (`sources.py`).
export type Source = Schemas["SourceOut"];

/** One supported source → target pair (`GET /migration/support-matrix`, 15 §2). */
export interface MigrationPair {
  source: string;
  target: string;
  release: string;
  status?: string;
  notes?: string | null;
}

export interface MigrationSupportMatrix {
  items: MigrationPair[];
}

/** `POST /migrate` answers with the run plus its migration job (13 §2.17). */
export type MigrationRun = Run & { migration_job_id?: string };
