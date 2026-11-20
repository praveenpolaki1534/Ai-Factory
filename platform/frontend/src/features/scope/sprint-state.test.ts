import { describe, expect, it } from "vitest";

import { type Sprint, sprintState } from "@/features/scope/sprints";

function sprint(checkpoint: string | null): Sprint {
  return { number: 1, points: 3, stories: [], tasks: [], done: 4, total: 4, checkpoint };
}

describe("sprint state", () => {
  it("shows a failed checkpoint that a later one superseded as validated, not failed", () => {
    expect(sprintState(sprint("failed"), true)).toEqual({
      tone: "fail",
      label: "Validation failed",
    });
    expect(sprintState(sprint("superseded"), true)).toEqual({
      tone: "ok",
      label: "Validated later",
    });
    // A state this page does not know falls back to the sprint's tasks.
    expect(sprintState(sprint("something_new"), true)).toEqual({ tone: "ok", label: "Tasks done" });
  });
});
