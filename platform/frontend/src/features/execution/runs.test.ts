import { describe, expect, it } from "vitest";

import type { Run } from "@/api/contract";
import { activeRun } from "@/features/execution/store";
import { chooseRun } from "@/features/execution/useExecutionFeed";

function run(id: string, run_no: number, status: Run["status"]): Run {
  return {
    id,
    project_id: "p1",
    run_no,
    kind: "build",
    status,
    phase: null,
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
    started_at: null,
    completed_at: null,
    created_at: "2026-11-05T10:00:00.000Z",
    updated_at: "2026-11-05T10:00:00.000Z",
  };
}

// Newest first, as GET /runs returns them.
const R3 = run("r3", 3, "completed");
const R2 = run("r2", 2, "paused");
const R1 = run("r1", 1, "failed");
const RUNS = [R3, R2, R1];

describe("run selection", () => {
  it("follows the active run, else the latest one", () => {
    expect(chooseRun(RUNS, null)?.id).toBe("r2");
    expect(chooseRun([R3, R1], null)?.id).toBe("r3");
    expect(chooseRun([], null)).toBeNull();
  });

  it("shows the run the person picked, and falls back when it is gone", () => {
    expect(chooseRun(RUNS, "r1")?.id).toBe("r1");
    expect(chooseRun(RUNS, "r9")?.id).toBe("r2");
  });

  it("keeps the controls on the active run while an older one is viewed", () => {
    expect(activeRun({ runs: RUNS, run: R1 })?.id).toBe("r2");
    expect(activeRun({ runs: [R3], run: R3 })).toBeNull();
    // Before the run list loads, the hydrated run counts when it is still going.
    expect(activeRun({ runs: [], run: run("r4", 4, "running") })?.id).toBe("r4");
  });
});
