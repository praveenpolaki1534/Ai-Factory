import { describe, expect, it } from "vitest";

import type { Task } from "@/api/contract";
import { deriveStages, stageOf } from "@/features/workflow/stages";

function task(
  id: string,
  role: string,
  type: string,
  status: Task["status"],
  extra: Partial<Task> = {},
): Task {
  return {
    id,
    run_id: "r",
    key: id,
    role,
    task_type: type,
    title: id,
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

describe("workflow stages", () => {
  it("maps planner task types to stages, and falls back to the role for event stubs", () => {
    expect(stageOf({ task_type: "implement_db_migration", role: "backend_dev" })).toBe("database");
    expect(stageOf({ task_type: "", role: "debugging" })).toBe("debugging");
  });

  it("derives status, progress, dependencies and outputs from the run's tasks", () => {
    const tasks = [
      task("arch", "architect", "design_architecture", "completed", {
        started_at: "2026-11-05T10:00:00Z",
        completed_at: "2026-11-05T10:05:00Z",
        owned_paths: ["docs/architecture.md"],
      }),
      task("be1", "backend_dev", "implement_backend", "completed"),
      task("be2", "backend_dev", "implement_backend", "running", {
        started_at: "2026-11-05T10:06:00Z",
      }),
    ];
    const stages = deriveStages(tasks, [{ from: "arch", to: "be1", kind: "hard" }], [], null);
    const byId = Object.fromEntries(stages.map((s) => [s.def.id, s]));
    expect(stages).toHaveLength(12);
    expect(byId.architecture).toMatchObject({
      status: "completed",
      outputs: ["docs/architecture.md"],
    });
    expect(byId.backend).toMatchObject({
      status: "active",
      total: 2,
      completed: 1,
      progress: 0.5,
      dependsOn: ["architecture"],
    });
    expect(byId.testing?.status).toBe("not_planned");
    expect(byId.debugging?.note).toBe("Starts when a check fails");
  });

  it("marks delivery done only when the run completed", () => {
    expect(deriveStages([], [], [], { status: "running" }).at(-1)?.status).toBe("not_planned");
    expect(deriveStages([], [], [], { status: "completed" }).at(-1)).toMatchObject({
      status: "completed",
      note: "Run completed",
    });
  });

  it("does not call a stage failed for a task that was replaced in a completed run", () => {
    const tasks = [
      task("fe-tests", "testing", "generate_tests", "blocked"),
      task("fe-tests-a", "testing", "generate_tests", "completed"),
      task("fe-tests-b", "testing", "generate_tests", "completed"),
    ];
    const testing = (status: string) =>
      deriveStages(tasks, [], [], { status } as never).find((s) => s.def.id === "testing");

    expect(testing("running")).toMatchObject({ status: "failed", total: 3, failed: 1 });
    expect(testing("completed")).toMatchObject({
      status: "completed",
      total: 2,
      completed: 2,
      failed: 0,
      note: null,
      detail: "1 task was replaced during the run",
    });
  });
});
