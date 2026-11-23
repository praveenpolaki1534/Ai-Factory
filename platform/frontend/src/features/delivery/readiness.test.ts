import { describe, expect, it } from "vitest";

import { readiness } from "@/features/delivery/readiness";

const base = {
  projectStatus: "completed",
  run: { run_no: 3, status: "completed" as const, failure_reason: null },
  gates: [{ gateType: "unit_tests", status: "pass", blocking: true, blockers: 0 }],
  mustNotImplemented: 0,
  openConflicts: 0,
  failedTasks: 0,
};

describe("production readiness (FR-QG-03)", () => {
  it("follows the backend's completed verdict", () => {
    expect(readiness(base)).toEqual({ ready: true, reasons: [] });
  });

  it("never claims ready while the run is in progress", () => {
    const result = readiness({
      ...base,
      projectStatus: "testing",
      run: { ...base.run, status: "running" },
    });
    expect(result.ready).toBe(false);
    expect(result.reasons).toEqual(["Run #3 is still in progress."]);
  });

  it("explains a failed run with its gate, requirement and task evidence", () => {
    const result = readiness({
      ...base,
      projectStatus: "failed",
      run: { run_no: 3, status: "failed", failure_reason: "gates_failed" },
      gates: [
        { gateType: "api_tests", status: "fail", blocking: true, blockers: 2 },
        { gateType: "code_review", status: "fail", blocking: false, blockers: 1 },
      ],
      mustNotImplemented: 2,
      openConflicts: 1,
      failedTasks: 1,
    });
    expect(result.ready).toBe(false);
    expect(readiness({ ...base, projectStatus: "failed", mustUnverified: 3 }).reasons).toContain(
      "3 must-have requirements are built but not verified by a test.",
    );
    expect(result.reasons).toEqual([
      "Run #3 failed: gates failed.",
      "The api tests gate failed (2 blocking findings).",
      "2 must-have requirements are not implemented.",
      "1 requirement conflict is unresolved.",
      "1 task failed or is blocked.",
    ]);
  });

  it("says why when nothing has run", () => {
    expect(readiness({ ...base, projectStatus: "created", run: null, gates: [] }).reasons).toEqual([
      "No run has finished yet.",
    ]);
  });
});
