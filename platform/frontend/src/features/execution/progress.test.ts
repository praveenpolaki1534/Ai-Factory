import { describe, expect, it } from "vitest";

import {
  countsText,
  isPlatformManaged,
  liveSignature,
  timeLeftText,
} from "@/features/execution/progress";

describe("run progress text", () => {
  it("counts the tasks, and the stopped ones only when there are any", () => {
    expect(countsText({ done: 12, running: 2, left: 9, stopped: 0, total: 23 })).toBe(
      "12 done · 2 running · 9 left",
    );
    expect(countsText({ done: 1, running: 0, left: 0, stopped: 1, total: 2 })).toBe(
      "1 done · 0 running · 0 left · 1 stopped",
    );
  });

  it("says the time left is an estimate", () => {
    const note = "An estimate from how long the finished tasks took.";
    expect(timeLeftText({ time_left: null })).toBeNull();
    expect(timeLeftText({ time_left: { seconds: 30, samples: 3, is_estimate: true, note } })).toBe(
      "Less than a minute of tasks left (estimate)",
    );
    expect(
      timeLeftText({ time_left: { seconds: 3720, samples: 8, is_estimate: true, note } }),
    ).toBe("About 1h 02m left (estimate)");
  });

  it("changes its signature when a task or the run moves", () => {
    const run = { status: "running", phase: "developing" };
    const before = liveSignature(run, { a: { status: "running" }, b: { status: "pending" } });
    expect(liveSignature(run, { b: { status: "pending" }, a: { status: "running" } })).toBe(before);
    expect(liveSignature(run, { a: { status: "completed" }, b: { status: "pending" } })).not.toBe(
      before,
    );
    expect(liveSignature({ ...run, phase: "testing" }, {})).not.toBe(liveSignature(run, {}));
  });

  it("leaves a checkpoint's debugging tasks to the platform", () => {
    expect(isPlatformManaged({ inserted_cause: "debug" })).toBe(true);
    expect(isPlatformManaged({ inserted_cause: "plan" })).toBe(false);
  });
});
