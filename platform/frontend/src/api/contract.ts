/**
 * Hand-written types for API resources that are not in `schema.gen.ts` yet.
 *
 * The backend is built in parallel with this UI. Runs and tasks mirror `aifp/api/v1/runs.py`
 * exactly; the rest follow 13 §2 (API specification). When an endpoint lands in the backend's
 * OpenAPI document, regenerate `schema.gen.ts` (`npm run gen:api`) and move its callers to the
 * generated types. Clients must tolerate unknown enum values (13 §1.1), so every mapping over
 * these unions has a default branch.
 */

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

export interface Run {
  id: string;
  project_id: string;
  run_no: number;
  kind: string;
  status: RunStatus;
  phase: string | null;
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
  summary: RunSummary;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

/** `summary` is free-form until the orchestrator fills it (13 §2.0 Run.summary). */
export interface RunSummary {
  tasks?: Partial<Record<TaskStatus, number>>;
  gates?: { pass?: number; fail?: number };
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

export interface AgentRow {
  role: string;
  responsibility: string;
  current_task: { id: string; title: string; task_key: string } | null;
  status: string;
  model: string | null;
  tier: string | null;
  tokens: { input: number; output: number; cache_read: number };
  cost_usd: string;
  started_at: string | null;
  completed_at: string | null;
  retry_count: number;
  executions: number;
}

export interface AgentExecution {
  id: string;
  task_id: string;
  run_id: string;
  role: string;
  attempt_no: number;
  status: string;
  model: string;
  provider: string;
  tier: string;
  effort: string | null;
  escalated: boolean;
  tool_turns: number;
  usage: {
    input_tokens: number;
    output_tokens: number;
    cache_read_input_tokens: number;
    cache_write_input_tokens: number;
    cost_usd: string;
  };
  started_at: string | null;
  completed_at: string | null;
  error: { code?: string; message?: string } | null;
}

export interface AgentMessage {
  seq: number;
  kind: string;
  content: string | null;
  content_url: string | null;
  created_at: string;
}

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

export interface FileEntry {
  path: string;
  type: "file" | "dir";
  size?: number;
  language?: string;
  flags?: FileFlags;
}

export interface FileTree {
  ref: string;
  commit_sha: string;
  path: string;
  entries: FileEntry[];
  truncated: boolean;
}

export interface FileContent {
  path: string;
  ref: string;
  content: string | null;
  language?: string | null;
  size?: number;
  truncated?: boolean;
  download_url?: string | null;
}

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

export interface SearchHit {
  path: string;
  line?: number;
  preview?: string;
}

export interface Commit {
  sha: string;
  message: string;
  author_kind: string;
  author_name?: string;
  task_id: string | null;
  run_id: string | null;
  stats?: { insertions: number; deletions: number; files_changed: number };
  created_at: string;
}

// ---------------------------------------------------------------- versions and export (13 §2.16, §2.23)

export interface Version {
  id: string;
  version_no: number;
  kind: string;
  label: string | null;
  description: string | null;
  git_ref: string;
  commit_sha: string;
  run_id: string | null;
  created_at: string;
}

export interface ExportJob {
  id: string;
  kind: string;
  status: string;
  size_bytes: number | null;
  sha256: string | null;
  download_expires_at: string | null;
  error: { code?: string; message?: string } | null;
  created_at: string;
}

// ---------------------------------------------------------------- preview, sandboxes, logs (13 §2.18, §2.19)

export interface PreviewSession {
  id: string;
  service_name: string;
  status: string;
  container_port: number;
  url: string | null;
}

export interface PreviewState {
  sandbox: { id: string; status: string; image?: string } | null;
  sessions: PreviewSession[];
}

export interface Sandbox {
  id: string;
  kind: string;
  status: string;
  services?: string[];
  created_at?: string;
}

export interface LogLine {
  id?: number;
  source: string;
  sandbox_id: string | null;
  exec_id: string | null;
  stream: string;
  seq: number;
  text: string;
  ts: string;
}

// ---------------------------------------------------------------- tests and gates (13 §2.20)

export interface TestRun {
  id: string;
  suite_kind: string;
  framework: string | null;
  status: string;
  exit_code: number | null;
  tests_total: number | null;
  tests_failed: number | null;
  tests_passed?: number | null;
  tests_skipped?: number | null;
  coverage_line_pct: number | null;
  duration_ms?: number | null;
  run_id: string | null;
  created_at: string;
}

export interface TestResult {
  id: string;
  name: string;
  classname?: string | null;
  status: string;
  duration_ms: number | null;
  message: string | null;
}

export interface GateResult {
  id: string;
  gate_type: string;
  status: string;
  blocking: boolean;
  blockers_count: number;
  summary?: string | null;
  created_at: string;
}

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
  "run.created",
  "run.status_changed",
  "run.phase_changed",
  "run.plan_ready",
  "run.cancel_requested",
  "run.pause_requested",
  "run.completed",
  "task.created",
  "task.status_changed",
  "task.committed",
  "task.lease_lost",
  "agent.started",
  "agent.step",
  "agent.tool_call",
  "agent.message",
  "agent.completed",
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
  "budget.warning",
  "budget.exhausted",
  "export.status_changed",
] as const;

// ---------------------------------------------------------------- org dashboard (13 §2.4)

export interface OrgDashboard {
  projects: { total: number; active: number; completed: number; failed: number; paused: number };
  agents: { running: number };
  executions: { failed: number; window: string };
  tokens: { input: number; output: number; cache_read: number; window: string };
  cost: { window_usd: string; month_to_date_usd: string; org_budget_limit_usd: string | null };
  success_rate: { value: number | null; definition: string; window: string };
  /** Not in 13 §2.4 yet: shown only when the API reports them. */
  build_success_rate?: { value: number | null; definition?: string; window?: string } | null;
  test_pass_rate?: { value: number | null; definition?: string; window?: string } | null;
  recent_activity: {
    id: number;
    type: string;
    project: { id: string; name: string };
    summary: string;
    created_at: string;
  }[];
  recent_projects: {
    id: string;
    name: string;
    mode: string;
    status: string;
    last_activity_at: string;
  }[];
}

// ---------------------------------------------------------------- sources and migration (13 §2.8, §2.17)

export interface Source {
  id: string;
  kind: string;
  provider: string | null;
  repo_url: string | null;
  requested_ref: string | null;
  status: string;
  auth_kind: string | null;
}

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
