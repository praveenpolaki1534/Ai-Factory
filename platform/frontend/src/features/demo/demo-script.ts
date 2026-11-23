/**
 * SIMULATED DATA. A scripted build run used only by the isolated `/demo/office` replay.
 * Every step is an SSE envelope in the 13 §3.3 shape, applied through the production reducer, so
 * the replay exercises the same code path as a live run. Never imported by project pages.
 */
import type { EventEnvelope, PlanEdge, Run, Task } from "@/api/contract";

export const DEMO_PROJECT_ID = "demo-project";
export const DEMO_RUN_ID = "demo-run";

interface TaskSpec {
  id: string;
  key: string;
  role: string;
  type: string;
  title: string;
  paths: string[];
  deps: string[];
}

const TASKS: TaskSpec[] = [
  {
    id: "req",
    key: "requirements.spec",
    role: "requirements_analyst",
    type: "extract_requirements",
    title: "Extract requirements from the PRD",
    paths: [".ai-factory/spec.md"],
    deps: [],
  },
  {
    id: "research",
    key: "research.stack",
    role: "research",
    type: "research_stack",
    title: "Recommend the stack",
    paths: ["docs/research/stack.md"],
    deps: [],
  },
  {
    id: "arch",
    key: "architecture.design",
    role: "architect",
    type: "design_architecture",
    title: "Design the architecture and API contracts",
    paths: ["docs/architecture.md"],
    deps: ["req", "research"],
  },
  {
    id: "db",
    key: "db.schema",
    role: "database",
    type: "design_database",
    title: "Design the orders and catalog schema",
    paths: ["backend/migrations/**"],
    deps: ["arch"],
  },
  {
    id: "ui",
    key: "ui.system",
    role: "uiux",
    type: "design_ui",
    title: "Design tokens and page skeletons",
    paths: ["frontend/src/styles/**"],
    deps: ["arch"],
  },
  {
    id: "be",
    key: "backend.orders.api",
    role: "backend_dev",
    type: "implement_backend",
    title: "Orders API (create, list, cancel)",
    paths: ["backend/app/orders/**"],
    deps: ["db"],
  },
  {
    id: "fe",
    key: "frontend.storefront",
    role: "frontend_dev",
    type: "implement_frontend",
    title: "Storefront, cart and checkout pages",
    paths: ["frontend/src/pages/**"],
    deps: ["ui"],
  },
  {
    id: "int",
    key: "integrate.api",
    role: "integrator",
    type: "integrate",
    title: "Wire the storefront to the orders API",
    paths: ["frontend/src/api/**"],
    deps: ["be", "fe"],
  },
  {
    id: "test",
    key: "tests.api",
    role: "testing",
    type: "generate_tests",
    title: "API and end-to-end tests",
    paths: ["backend/tests/**"],
    deps: ["int"],
  },
  {
    id: "devops",
    key: "devops.compose",
    role: "devops",
    type: "generate_devops",
    title: "Dockerfiles, compose and CI",
    paths: ["Dockerfile", "compose.yaml"],
    deps: ["int"],
  },
  {
    id: "review",
    key: "review.code",
    role: "code_review",
    type: "review_code",
    title: "Review the changes",
    paths: [],
    deps: ["test"],
  },
  {
    id: "sec",
    key: "review.security",
    role: "security",
    type: "security_review",
    title: "Security review",
    paths: [],
    deps: ["test"],
  },
  {
    id: "docs",
    key: "docs.readme",
    role: "documentation",
    type: "generate_docs",
    title: "README, install and API docs",
    paths: ["README.md", "docs/**"],
    deps: ["review", "sec"],
  },
];

const DEBUG: TaskSpec = {
  id: "debug",
  key: "debug.orders.cancel",
  role: "debugging",
  type: "debug_failure",
  title: "Fix the failing cancel-order test",
  paths: ["backend/app/orders/service.py"],
  deps: ["test"],
};

/** The follow-up a change request creates for the owner of the files (followups.request_change):
 * the backend developer asks the database designer to add the cart total to the order schema. */
const CHANGE: TaskSpec = {
  id: "cr",
  key: "cr-backend.orders.api-1",
  role: "database",
  type: "design_database",
  title: "Change backend/app/models/order.py for backend.orders.api",
  paths: ["backend/app/models/order.py"],
  deps: [],
};

const taskId = (id: string) => `demo-task-${id}`;

function toTask(spec: TaskSpec): Task {
  return {
    id: taskId(spec.id),
    run_id: DEMO_RUN_ID,
    key: spec.key,
    role: spec.role,
    task_type: spec.type,
    title: spec.title,
    status: "pending",
    wait_reason: null,
    blocked_reason: null,
    priority: 50,
    critical_path: 0,
    owned_paths: spec.paths,
    gates: [],
    requirement_keys: [],
    is_mandatory: true,
    attempt_count: 0,
    max_attempts: 3,
    retry_at: null,
    inserted_cause: "plan",
    started_at: null,
    completed_at: null,
  };
}

export function demoSnapshot(now: string): { run: Run; tasks: Task[] } {
  return {
    run: {
      id: DEMO_RUN_ID,
      project_id: DEMO_PROJECT_ID,
      run_no: 1,
      kind: "build",
      status: "queued",
      phase: null,
      failure_reason: null,
      cancel_reason: null,
      trigger: "user",
      requested_by: null,
      plan_version: 1,
      git_branch: "aif/run/1",
      parent_run_id: null,
      cancel_requested_at: null,
      pause_requested_at: null,
      pause_mode: null,
      summary: {},
      started_at: now,
      completed_at: null,
      created_at: now,
      updated_at: now,
    },
    tasks: TASKS.map(toTask),
  };
}

export const DEMO_EDGES: PlanEdge[] = [...TASKS, DEBUG].flatMap((t) =>
  t.deps.map((d) => ({ from: taskId(d), to: taskId(t.id), kind: "hard" })),
);

export interface Step {
  at: number;
  type: string;
  task?: string;
  data: Record<string, unknown>;
}

const MODEL: Record<string, string> = {
  requirements_analyst: "claude-sonnet-5-5",
  research: "claude-sonnet-5-5",
  architect: "claude-opus-5-5",
  security: "claude-opus-5-5",
};

/** The scripted run, in seconds at 1× speed. */
export function demoSteps(): Step[] {
  const steps: Step[] = [];
  const exec = new Map<string, string>();
  const attempts = new Map<string, number>();
  const add = (at: number, type: string, data: Record<string, unknown> = {}, task?: string) => {
    steps.push({ at, type, data, ...(task ? { task } : {}) });
  };
  const status = (
    at: number,
    id: string,
    from: string,
    to: string,
    extra: Record<string, unknown> = {},
  ) => {
    add(at, "task.status_changed", { task_id: taskId(id), from, to, ...extra }, id);
  };
  const roleOf = (id: string) =>
    [DEBUG, CHANGE, ...TASKS].find((t) => t.id === id)?.role ?? "orchestrator";
  const start = (at: number, id: string) => {
    const attempt = (attempts.get(id) ?? 0) + 1;
    attempts.set(id, attempt);
    const execution = `demo-exec-${id}-${String(attempt)}`;
    exec.set(id, execution);
    const role = roleOf(id);
    status(at, id, attempt > 1 ? "waiting" : "ready", "running", { attempt });
    add(
      at + 0.1,
      "agent.started",
      {
        agent_execution_id: execution,
        role,
        attempt_no: attempt,
        model: MODEL[role] ?? "claude-sonnet-5-5",
        tier: role === "architect" || role === "security" ? "t3_reasoning" : "t2_balanced",
        effort: "medium",
        escalated: false,
      },
      id,
    );
  };
  const tool = (at: number, id: string, toolName: string, summary: string, duration = 1.2) => {
    const execution = exec.get(id) ?? "";
    add(
      at,
      "agent.tool_call",
      { agent_execution_id: execution, tool: toolName, summary, status: "started" },
      id,
    );
    add(
      at + duration,
      "agent.tool_call",
      {
        agent_execution_id: execution,
        tool: toolName,
        summary,
        status: "ok",
        duration_ms: duration * 1000,
      },
      id,
    );
    add(
      at + duration + 0.05,
      "llm.usage",
      {
        agent_execution_id: execution,
        model: MODEL[roleOf(id)] ?? "claude-sonnet-5-5",
        input_tokens: 9000 + summary.length * 120,
        output_tokens: 900 + summary.length * 14,
        cache_read_input_tokens: 6200,
        cache_write_input_tokens: 800,
        cost_usd: (0.02 + summary.length / 4000).toFixed(6),
        status: "ok",
      },
      id,
    );
  };
  const finish = (at: number, id: string, paths: string[] = []) => {
    const execution = exec.get(id) ?? "";
    if (paths.length > 0)
      add(
        at - 0.2,
        "task.committed",
        {
          commit_sha: `c0ffee${id}`,
          paths,
          insertions: 40 + paths.length * 37,
          deletions: paths.length * 3,
        },
        id,
      );
    add(
      at,
      "agent.completed",
      { agent_execution_id: execution, status: "completed", tool_turns: 4, cost_usd: "0.18" },
      id,
    );
    status(at + 0.1, id, "running", "completed");
  };
  const ready = (at: number, ...ids: string[]) => {
    for (const id of ids) status(at, id, "pending", "ready");
  };
  const phase = (at: number, from: string | null, to: string) => {
    add(at, "run.phase_changed", { run_id: DEMO_RUN_ID, run_no: 1, from, to });
  };

  add(0, "run.status_changed", { run_id: DEMO_RUN_ID, run_no: 1, from: "queued", to: "running" });
  phase(0.4, null, "analyzing");
  ready(0.8, "req", "research");
  start(1.2, "req");
  start(1.6, "research");
  tool(2.4, "req", "fs.read", "fs.read docs/PRD_v3.pdf (42 pages)", 1.6);
  tool(3.0, "research", "web.search", "web.search FastAPI vs Django for an orders API");
  tool(5.0, "req", "spec.write", "spec.write 84 requirements, 12 user stories");
  finish(6.6, "research", ["docs/research/stack.md"]);
  add(
    7.4,
    "agent.message",
    {
      agent_execution_id: "demo-exec-req-1",
      kind: "agent_note",
      preview: "Two requirements conflict on guest checkout; flagged for the architect.",
    },
    "req",
  );
  finish(8.8, "req", [".ai-factory/spec.md", ".ai-factory/requirements.json"]);
  add(9.4, "run.plan_ready", {
    run_id: DEMO_RUN_ID,
    run_no: 1,
    plan_version: 1,
    tasks_total: TASKS.length,
  });
  phase(9.6, "analyzing", "planning");
  ready(9.8, "arch");
  start(10.2, "arch");
  tool(13.0, "arch", "fs.write", "fs.write docs/architecture.md (+212 −0)", 1.8);
  tool(15.0, "arch", "fs.write", "fs.write docs/adr/0001-orders-service.md (+48 −0)");
  finish(16.6, "arch", ["docs/architecture.md", "docs/adr/0001-orders-service.md"]);
  phase(17.0, "planning", "architecture_ready");
  ready(17.2, "db", "ui");
  start(17.6, "db");
  start(18.0, "ui");
  tool(18.8, "db", "fs.apply_patch", "fs.apply_patch backend/app/models/order.py (+64 −0)");
  tool(19.4, "ui", "fs.apply_patch", "fs.apply_patch frontend/src/styles/tokens.css (+88 −0)");
  tool(21.0, "db", "sandbox.exec", "sandbox.exec alembic upgrade head");
  tool(21.8, "ui", "fs.apply_patch", "fs.apply_patch frontend/src/components/Layout.tsx (+51 −0)");
  finish(23.4, "db", ["backend/app/models/order.py", "backend/migrations/versions/0001_orders.py"]);
  finish(24.0, "ui", ["frontend/src/styles/tokens.css", "frontend/src/components/Layout.tsx"]);
  phase(24.3, "architecture_ready", "developing");
  ready(24.5, "be", "fe");
  start(24.8, "be");
  start(25.2, "fe");
  tool(26.0, "be", "fs.apply_patch", "fs.apply_patch backend/app/orders/router.py (+120 −0)", 1.6);
  tool(26.6, "fe", "fs.apply_patch", "fs.apply_patch frontend/src/pages/Cart.tsx (+96 −0)", 1.6);
  // A change request, as the backend records one: the requester waits, a follow-up task appears
  // for the files' owner, the two meet in the meeting room, then each goes back to work.
  add(
    28.8,
    "agent.message",
    {
      agent_execution_id: "demo-exec-be-1",
      kind: "agent_note",
      preview: "The order schema needs the cart total; asking the database designer to add it.",
    },
    "be",
  );
  add(
    29.0,
    "agent.completed",
    { agent_execution_id: "demo-exec-be-1", status: "change_request", tool_turns: 3 },
    "be",
  );
  status(29.1, "be", "running", "waiting", { reason: "change_request" });
  add(
    29.2,
    "task.created",
    { task_id: taskId(CHANGE.id), key: CHANGE.key, role: CHANGE.role, cause: "change_request" },
    CHANGE.id,
  );
  tool(30.0, "fe", "fs.apply_patch", "fs.apply_patch frontend/src/pages/Checkout.tsx (+132 −0)");
  ready(31.8, CHANGE.id);
  start(32.2, CHANGE.id);
  tool(32.8, CHANGE.id, "fs.apply_patch", "fs.apply_patch backend/app/models/order.py (+4 −0)");
  finish(34.0, CHANGE.id, ["backend/app/models/order.py"]);
  start(34.2, "be");
  tool(34.6, "be", "fs.apply_patch", "fs.apply_patch backend/app/orders/service.py (+74 −2)");
  tool(35.4, "be", "sandbox.exec", "sandbox.exec pytest -q backend/tests/test_orders.py", 0.9);
  finish(36.4, "be", ["backend/app/orders/router.py", "backend/app/orders/service.py"]);
  finish(36.8, "fe", ["frontend/src/pages/Cart.tsx", "frontend/src/pages/Checkout.tsx"]);
  phase(37.2, "developing", "integrating");
  ready(37.4, "int");
  start(37.6, "int");
  add(38.0, "gate.started", { gate_type: "compile", attempt: 1 });
  tool(38.6, "int", "fs.apply_patch", "fs.apply_patch frontend/src/api/orders.ts (+58 −0)");
  add(41.0, "gate.completed", {
    gate_result_id: "demo-gate-1",
    gate_type: "compile",
    status: "pass",
    blocking: true,
    blockers_count: 0,
  });
  finish(42.0, "int", ["frontend/src/api/orders.ts"]);
  phase(42.4, "integrating", "testing");
  ready(42.6, "test", "devops");
  start(42.8, "test");
  start(43.2, "devops");
  add(43.6, "test.run_started", {
    test_run_id: "demo-tests-1",
    suite_kind: "api",
    framework: "pytest",
  });
  tool(44.0, "test", "sandbox.exec", "sandbox.exec pytest -q backend/tests", 3.2);
  tool(44.6, "devops", "fs.write", "fs.write compose.yaml (+42 −0)");
  add(48.0, "test.run_completed", {
    test_run_id: "demo-tests-1",
    status: "failed",
    exit_code: 1,
    tests_total: 42,
    tests_failed: 1,
    coverage_line_pct: 81.4,
  });
  add(48.2, "gate.completed", {
    gate_result_id: "demo-gate-2",
    gate_type: "api_tests",
    status: "fail",
    blocking: true,
    blockers_count: 1,
  });
  status(48.4, "test", "running", "waiting", { wait_reason: "debug_fix" });
  add(
    48.6,
    "task.created",
    {
      task_id: taskId(DEBUG.id),
      key: DEBUG.key,
      role: DEBUG.role,
      title: DEBUG.title,
      task_type: DEBUG.type,
      status: "pending",
      cause: "debug",
    },
    DEBUG.id,
  );
  phase(48.8, "testing", "debugging");
  ready(49.0, DEBUG.id);
  start(49.3, DEBUG.id);
  tool(50.2, DEBUG.id, "fs.read", "fs.read backend/app/orders/service.py");
  tool(
    51.8,
    DEBUG.id,
    "sandbox.exec",
    "sandbox.exec pytest backend/tests/test_orders.py -k cancel",
    1.6,
  );
  tool(54.0, DEBUG.id, "fs.apply_patch", "fs.apply_patch backend/app/orders/service.py (+6 −2)");
  finish(56.0, DEBUG.id, ["backend/app/orders/service.py"]);
  finish(57.0, "devops", ["Dockerfile", "compose.yaml", ".github/workflows/ci.yml"]);
  phase(57.2, "debugging", "testing");
  start(57.4, "test");
  add(57.8, "test.run_started", {
    test_run_id: "demo-tests-2",
    suite_kind: "api",
    framework: "pytest",
  });
  tool(58.0, "test", "sandbox.exec", "sandbox.exec pytest -q backend/tests", 2.6);
  add(61.0, "test.run_completed", {
    test_run_id: "demo-tests-2",
    status: "passed",
    exit_code: 0,
    tests_total: 42,
    tests_failed: 0,
    coverage_line_pct: 83.2,
  });
  add(61.2, "gate.completed", {
    gate_result_id: "demo-gate-3",
    gate_type: "api_tests",
    status: "pass",
    blocking: true,
    blockers_count: 0,
  });
  finish(61.6, "test", ["backend/tests/test_orders.py", "frontend/e2e/checkout.spec.ts"]);
  phase(62.0, "testing", "reviewing");
  ready(62.2, "review", "sec");
  start(62.4, "review");
  start(62.8, "sec");
  tool(63.6, "review", "git.diff", "git.diff aif/run/1 (12 files, +840 −33)", 2.4);
  tool(64.2, "sec", "scan.run", "scan.run semgrep and dependency audit", 2.8);
  finish(68.0, "review");
  add(68.6, "gate.completed", {
    gate_result_id: "demo-gate-4",
    gate_type: "security",
    status: "pass",
    blocking: true,
    blockers_count: 0,
  });
  finish(69.0, "sec");
  ready(69.4, "docs");
  start(69.6, "docs");
  tool(70.4, "docs", "fs.write", "fs.write README.md (+164 −12)");
  tool(72.4, "docs", "fs.write", "fs.write docs/api.md (+230 −0)");
  finish(75.0, "docs", ["README.md", "docs/api.md", "docs/install.md"]);
  add(75.6, "project.checkpoint_created", {
    version_id: "demo-v1",
    version_no: 1,
    git_ref: "aif/cp/1",
    commit_sha: "c0ffee",
    kind: "run_end",
  });
  add(76.0, "run.status_changed", {
    run_id: DEMO_RUN_ID,
    run_no: 1,
    from: "running",
    to: "completed",
  });
  // The two agents of the change request need time to walk to the meeting room and talk: the
  // rest of the run waits for their meeting.
  return steps
    .map((s) => (s.at < MEETING_FROM ? s : { ...s, at: s.at + MEETING_TIME }))
    .sort((a, b) => a.at - b.at);
}

/** When the change request's follow-up is picked up (script seconds), and how long the meeting
 * before it lasts at 1× speed. */
const MEETING_FROM = 31;
const MEETING_TIME = 18;

export const DEMO_DURATION = 77 + MEETING_TIME;

export function toEnvelope(step: Step, id: number, ts: string): EventEnvelope {
  return {
    id: String(id),
    type: step.type,
    ts,
    project_id: DEMO_PROJECT_ID,
    run_id: DEMO_RUN_ID,
    task_id: step.task ? taskId(step.task) : null,
    data: step.data,
  };
}
