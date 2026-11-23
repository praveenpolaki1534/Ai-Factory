import { describe, expect, it } from "vitest";

import type { EventEnvelope, Run, Task } from "@/api/contract";
import { applyEvents, emptyState, hydrate } from "@/features/execution/reducer";

const RUN: Run = {
  id: "run-1",
  project_id: "p1",
  run_no: 3,
  kind: "build",
  status: "running",
  phase: "developing",
  failure_reason: null,
  cancel_reason: null,
  trigger: "user",
  requested_by: null,
  plan_version: 1,
  git_branch: null,
  parent_run_id: null,
  cancel_requested_at: null,
  pause_requested_at: null,
  pause_mode: null,
  summary: {},
  started_at: "2026-11-05T10:00:00.000Z",
  completed_at: null,
  created_at: "2026-11-05T10:00:00.000Z",
  updated_at: "2026-11-05T10:00:00.000Z",
};

function task(id: string, role: string, status: Task["status"], extra: Partial<Task> = {}): Task {
  return {
    id,
    run_id: RUN.id,
    key: `${role}.${id}`,
    role,
    task_type: role === "backend_dev" ? "implement_backend" : "generate_tests",
    title: `Task ${id}`,
    status,
    wait_reason: null,
    blocked_reason: null,
    priority: 50,
    critical_path: 0,
    owned_paths: [],
    gates: [],
    requirement_keys: [],
    is_mandatory: true,
    attempt_count: 0,
    max_attempts: 3,
    retry_at: null,
    inserted_cause: "plan",
    started_at: null,
    completed_at: null,
    ...extra,
  };
}

let nextId = 1;
function env(
  type: string,
  data: Record<string, unknown>,
  taskId: string | null = null,
  runId: string | null = RUN.id,
): EventEnvelope {
  return {
    id: String(nextId++),
    type,
    ts: new Date(Date.UTC(2026, 10, 5, 10, 0, nextId)).toISOString(),
    project_id: "p1",
    run_id: runId,
    task_id: taskId,
    data,
  };
}

function hydrated(tasks: Task[]) {
  return hydrate(emptyState("p1"), { run: RUN, tasks });
}

describe("execution reducer", () => {
  it("derives every robot from its role's tasks, idle when the role has none", () => {
    const state = hydrated([
      task("t1", "backend_dev", "running"),
      task("t2", "testing", "pending"),
    ]);
    expect(state.agents.backend_dev).toMatchObject({ placement: "desk", taskId: "t1" });
    expect(state.agents.testing).toMatchObject({
      robot: "waiting",
      placement: "lounge",
      label: "Waiting on dependencies",
    });
    expect(state.agents.documentation).toMatchObject({
      robot: "idle",
      placement: "lounge",
      label: "Not in this run",
    });
    expect(state.agents.orchestrator).toMatchObject({
      robot: "working",
      label: "Coordinating run #3",
    });
  });

  it("sends only agents with a task in hand to their rooms; the rest wait in the hall", () => {
    const state = hydrated([
      task("t1", "backend_dev", "running"),
      task("t2", "testing", "ready"),
      task("t3", "devops", "completed"),
      task("t4", "database", "failed"),
      task("t5", "uiux", "waiting", { wait_reason: "human_input" }),
    ]);
    expect(state.agents.backend_dev?.placement).toBe("desk");
    expect(state.agents.uiux?.placement).toBe("desk"); // paused mid-task on an answer
    expect(state.agents.testing?.placement).toBe("lounge");
    expect(state.agents.devops?.placement).toBe("lounge");
    expect(state.agents.database?.placement).toBe("lounge");
  });

  it("meets both agents of a change request in the meeting room, then sends each back to work", () => {
    const requester = task("t1", "frontend_dev", "waiting", {
      key: "ui-cart",
      wait_reason: "change_request",
    });
    const follow = task("t2", "backend_dev", "pending", {
      key: "cr-ui-cart-1",
      inserted_cause: "change_request",
    });
    const state = hydrated([requester, follow, task("t3", "testing", "pending")]);
    expect(state.agents.frontend_dev).toMatchObject({
      robot: "collaborating",
      placement: "meeting",
      label: "Discussing a change with Backend Developer",
    });
    expect(state.agents.backend_dev).toMatchObject({
      robot: "collaborating",
      placement: "meeting",
      label: "Discussing a change with Frontend Developer",
    });
    expect(state.agents.testing?.placement).toBe("lounge");

    // The owner starts the change: it goes to its desk, the requester back to its own.
    const next = applyEvents(state, [
      env("task.status_changed", { task_id: "t2", from: "pending", to: "running" }, "t2"),
    ]);
    expect(next.agents.backend_dev?.placement).toBe("desk");
    expect(next.agents.frontend_dev).toMatchObject({ robot: "waiting", placement: "desk" });
  });

  it("holds no meeting while either agent is busy with another task", () => {
    const state = hydrated([
      task("t1", "frontend_dev", "waiting", { key: "ui-cart", wait_reason: "change_request" }),
      task("t2", "backend_dev", "pending", {
        key: "cr-ui-cart-1",
        inserted_cause: "change_request",
      }),
      task("t3", "backend_dev", "running", { key: "api-orders" }),
    ]);
    expect(state.agents.backend_dev?.placement).toBe("desk");
    expect(state.agents.frontend_dev?.placement).toBe("desk");
  });

  it("moves the robot to its desk when the orchestrator's task.status_changed arrives (backend payload)", () => {
    const state = hydrated([task("t2", "testing", "pending")]);
    // Exactly what aifp/orchestrator/service.py emit_task() writes.
    const next = applyEvents(state, [
      env(
        "task.status_changed",
        { task_id: "t2", key: "testing.t2", from: "pending", to: "ready" },
        "t2",
      ),
      env(
        "task.status_changed",
        { task_id: "t2", key: "testing.t2", from: "ready", to: "running" },
        "t2",
      ),
    ]);
    expect(next.tasks.t2?.status).toBe("running");
    expect(next.agents.testing).toMatchObject({
      robot: "testing",
      placement: "desk",
      label: "Testing",
    });
    expect(next.timeline.at(-1)?.text).toBe("Test Engineer started Task t2");
  });

  it("distinguishes thinking, working and collaborating from agent events", () => {
    let state = hydrated([task("t1", "backend_dev", "running")]);
    state = applyEvents(state, [
      env(
        "agent.started",
        {
          agent_execution_id: "e1",
          role: "backend_dev",
          attempt_no: 1,
          model: "claude-sonnet-5-5",
          tier: "t2_balanced",
        },
        "t1",
      ),
    ]);
    expect(state.agents.backend_dev?.robot).toBe("thinking");
    state = applyEvents(state, [
      env(
        "agent.tool_call",
        {
          agent_execution_id: "e1",
          tool: "fs.apply_patch",
          summary: "fs.apply_patch backend/app/cart.py (+12 −3)",
          status: "started",
        },
        "t1",
      ),
    ]);
    expect(state.agents.backend_dev).toMatchObject({
      robot: "working",
      file: "backend/app/cart.py",
    });
    expect(state.files[0]).toMatchObject({
      path: "backend/app/cart.py",
      role: "backend_dev",
      kind: "edit",
    });
    state = applyEvents(state, [
      env(
        "agent.message",
        {
          agent_execution_id: "e1",
          kind: "request_change",
          preview: "Need the cart total in the order schema",
        },
        "t1",
      ),
    ]);
    expect(state.agents.backend_dev).toMatchObject({
      robot: "collaborating",
      placement: "meeting",
    });
  });

  it("shows retries and failures as warnings, never as progress", () => {
    let state = hydrated([task("t1", "backend_dev", "running", { attempt_count: 1 })]);
    state = applyEvents(state, [
      env("task.status_changed", { from: "running", to: "retrying", attempt: 2 }, "t1"),
    ]);
    expect(state.agents.backend_dev).toMatchObject({ robot: "failed", label: "Retrying 2/3" });
    state = applyEvents(state, [
      env("task.status_changed", { from: "retrying", to: "ready" }, "t1"),
      env("task.status_changed", { from: "ready", to: "running" }, "t1"),
      env(
        "task.status_changed",
        { from: "running", to: "failed", reason: "tests keep failing" },
        "t1",
      ),
    ]);
    expect(state.agents.backend_dev).toMatchObject({ robot: "failed", label: "Failed" });
    expect(state.timeline.at(-1)).toMatchObject({
      tone: "fail",
      text: "Task t1 failed: tests keep failing",
    });
  });

  it("asks for a REST refetch when an event mentions a task it has not loaded", () => {
    const state = hydrated([]);
    const next = applyEvents(state, [
      env(
        "task.created",
        { task_id: "t9", key: "debug.cancel", role: "debugging", cause: "debug" },
        "t9",
      ),
    ]);
    expect(next.needsRefetch).toBe(true);
    expect(next.tasks.t9).toMatchObject({ role: "debugging", status: "pending" });
  });

  it("ignores task events of another run and flags a new run for refetch", () => {
    const state = hydrated([task("t1", "backend_dev", "running")]);
    const other = applyEvents(state, [
      env("task.status_changed", { from: "running", to: "completed" }, "t1", "run-2"),
    ]);
    expect(other.tasks.t1?.status).toBe("running");
    const created = applyEvents(state, [
      env(
        "run.created",
        { run_id: "run-2", run_no: 4, kind: "build", status: "queued" },
        null,
        "run-2",
      ),
    ]);
    expect(created.needsRefetch).toBe(true);
    expect(created.timeline.at(-1)?.text).toBe("Build run #4 created");
  });

  it("keeps unchanged agent views by reference so other robots do not re-render", () => {
    const state = hydrated([
      task("t1", "backend_dev", "running"),
      task("t2", "frontend_dev", "running"),
    ]);
    const next = applyEvents(state, [
      env("task.status_changed", { from: "running", to: "completed" }, "t1"),
    ]);
    expect(next.agents.backend_dev).not.toBe(state.agents.backend_dev);
    expect(next.agents.frontend_dev).toBe(state.agents.frontend_dev);
  });

  it("starts a fresh history when the run selector switches runs", () => {
    let state = hydrated([task("t1", "backend_dev", "running")]);
    state = applyEvents(state, [
      env("task.status_changed", { from: "running", to: "completed" }, "t1"),
    ]);
    expect(state.timeline.length).toBeGreaterThan(0);
    const older: Run = { ...RUN, id: "run-0", run_no: 2, status: "completed" };
    const switched = hydrate(state, { run: older, tasks: [] });
    expect(switched.run?.id).toBe("run-0");
    expect(switched.timeline).toEqual([]);
    expect(switched.activity).toEqual({});
    expect(switched.agents.backend_dev).toMatchObject({ taskId: null, placement: "lounge" });
  });

  it("keeps events that arrived before the first snapshot", () => {
    const early = applyEvents(emptyState("p1"), [env("run.created", { run_no: 3, kind: "build" })]);
    expect(early.timeline.length).toBeGreaterThan(0);
    expect(hydrate(early, { run: RUN, tasks: [] }).timeline).toEqual(early.timeline);
  });

  it("does not let an older REST snapshot roll back a newer event", () => {
    let state = hydrated([task("t1", "backend_dev", "running")]);
    state = applyEvents(state, [
      env("task.status_changed", { from: "running", to: "completed" }, "t1"),
    ]);
    const stale = hydrate(state, { run: RUN, tasks: [task("t1", "backend_dev", "running")] });
    expect(stale.tasks.t1?.status).toBe("completed");
  });

  it("collects tests, gates and logs from their events", () => {
    const state = applyEvents(hydrated([task("t1", "testing", "running")]), [
      env("test.run_started", { test_run_id: "tr1", suite_kind: "api", framework: "pytest" }),
      env("test.run_completed", {
        test_run_id: "tr1",
        status: "failed",
        tests_total: 42,
        tests_failed: 1,
      }),
      env("gate.completed", {
        gate_type: "api_tests",
        status: "fail",
        blocking: true,
        blockers_count: 1,
      }),
      env(
        "log.lines",
        { source: "sandbox", stream: "stderr", first_seq: 7, lines: ["E assert 1 == 2"] },
        "t1",
      ),
    ]);
    expect(state.tests.tr1).toMatchObject({ status: "failed", total: 42, failed: 1 });
    expect(state.gates.api_tests).toMatchObject({ status: "fail", blockers: 1 });
    expect(state.logs[0]).toMatchObject({
      text: "E assert 1 == 2",
      stream: "stderr",
      seq: 7,
      role: "testing",
    });
    expect(state.timeline.map((e) => e.text)).toContain("Api tests failed (1 of 42)");
  });

  it("handles the orchestrator's triage, re-plan and analysis events", () => {
    const state = applyEvents(hydrated([task("t1", "backend_dev", "running")]), [
      env("run.analysis_ready", {
        run_id: RUN.id,
        run_no: 3,
        status: "completed",
        requirements: 12,
        open_conflicts: 1,
        ambiguities: 2,
      }),
      env("run.triage_requested", {
        run_id: RUN.id,
        run_no: 3,
        round: 1,
        cause: "gate_failed",
        tasks: [],
      }),
      env("run.replanned", {
        run_id: RUN.id,
        run_no: 3,
        plan_version: 2,
        round: 1,
        added: ["debug.fix"],
        modified: [],
        removed: [],
      }),
    ]);
    const texts = state.timeline.map((e) => e.text);
    expect(texts).toContain(
      "Analysis ready: 12 requirements, 1 conflicts and 2 ambiguities to review",
    );
    expect(texts).toContain("Orchestrator is triaging failing work (round 1)");
    expect(texts).toContain("Plan updated to v2: 1 added, 0 changed, 0 removed");
    expect(state.needsRefetch).toBe(true);
    expect(state.revisions.requirements).toBe(1);
  });

  it("names a wall-clock pause and moves the run's start past the outage", () => {
    // The host slept for 22 hours mid-run (the P10 load test): the server moved started_at.
    const state = applyEvents(hydrated([]), [
      env("run.clock_paused", {
        run_id: RUN.id,
        run_no: 3,
        gap_s: 22 * 3600 + 300,
        since: "2026-11-05T10:05:00.000Z",
      }),
    ]);
    expect(state.timeline.map((e) => e.text)).toContain(
      "Wall clock paused for 22h 05m: the platform was not running, so that time does not count against this run's limit",
    );
    expect(state.run?.started_at).toBe("2026-11-06T08:05:00.000Z");
    expect(state.needsRefetch).toBe(false);
  });

  it("says what a modernize run measured on the untouched code", () => {
    const state = applyEvents(hydrated([]), [
      env("run.baseline_started", { run_id: RUN.id, run_no: 3 }),
      env("run.baseline_recorded", {
        run_id: RUN.id,
        run_no: 3,
        commit: "a".repeat(40),
        gates: { compile: "pass", backend_start: "pass", security: "fail", build: "not_run" },
        tests: { total: 6, passed: 5, failed: 1, known: ["tests.test_notes::test_export"] },
      }),
    ]);
    expect(state.timeline.map((e) => [e.text, e.tone])).toEqual([
      ["Measuring the untouched code: build, start and every test suite", "busy"],
      ["Baseline recorded: 5 of 6 tests pass; 1 known failures; fails security", "warn"],
    ]);
  });

  it("bumps the inbox and requirement revisions so REST views refetch", () => {
    const state = applyEvents(
      hydrated([task("t1", "backend_dev", "waiting", { wait_reason: "human_input" })]),
      [
        env("approval.requested", {
          approval_id: "a1",
          kind: "plan",
          title: "Approve the plan",
          required_role: "editor",
        }),
        env(
          "question.asked",
          { question_id: "q1", question: "Which provider?", options: [] },
          "t1",
        ),
        env("requirement.created", { requirement_id: "r1", req_key: "REQ-1", kind: "functional" }),
      ],
    );
    expect(state.revisions).toMatchObject({ inbox: 2, requirements: 1 });
    expect(state.agents.backend_dev?.label).toBe("Waiting for your answer");
  });

  it("refreshes the architecture and module assignments when a version is recorded", () => {
    const state = applyEvents(hydrated([]), [
      env("architecture.recorded", { architecture_id: "a2", version: 2, modules: 5 }),
    ]);
    expect(state.revisions).toMatchObject({ architecture: 1, requirements: 1 });
    expect(state.timeline.at(-1)).toMatchObject({
      text: "Architecture version 2 recorded with 5 modules",
      role: "architect",
    });
  });

  it("explains ingestion, failures and quarantine releases, and refreshes the documents", () => {
    const state = applyEvents(hydrated([]), [
      env("document.ingested", {
        document_id: "d1",
        chunks: 12,
        token_count: 9000,
        page_count: 4,
        injection_verdict: "critical",
      }),
      env("document.status_changed", {
        document_id: "d2",
        from: "extracting",
        to: "failed",
        error: { code: "encrypted", detail: "The PDF is password protected" },
      }),
      env("document.chunk_released", {
        document_id: "d1",
        chunk_id: "c2",
        ordinal: 2,
        quarantined_chunks: 0,
      }),
    ]);
    expect(state.revisions.documents).toBe(3);
    expect(state.timeline.slice(-3).map((t) => [t.text, t.tone])).toEqual([
      ["Document ingested: 12 chunks; the injection scan quarantined suspicious text", "warn"],
      ["Document ingestion failed (encrypted)", "fail"],
      ["A quarantined chunk was released to agents; nothing is quarantined now", "warn"],
    ]);
  });

  it("records an interrupted agent in its activity", () => {
    let state = applyEvents(hydrated([task("t1", "backend_dev", "running")]), [
      env("agent.started", { agent_execution_id: "e1", role: "backend_dev", attempt_no: 1 }, "t1"),
    ]);
    state = applyEvents(state, [
      env("agent.interrupted", { agent_execution_id: "e1", reason: "worker_lost" }, "t1"),
    ]);
    expect(state.activity.backend_dev?.at(-1)?.text).toBe(
      "Backend Developer was interrupted (worker lost); the attempt continues",
    );
  });
});
