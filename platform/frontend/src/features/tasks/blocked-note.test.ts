import { describe, expect, it } from "vitest";

import { blockedNote } from "./blocked-note";

describe("blockedNote", () => {
  it("names the task a dependency-blocked task waits on", () => {
    const note = blockedNote("dependency_blocked:be-courses-learning");
    expect(note?.upstream).toBe("be-courses-learning");
    expect(note?.text).toContain("retries be-courses-learning first");
  });

  it("explains a task blocked for its own reason", () => {
    expect(blockedNote("stagnation")).toEqual({
      text: "It failed twice with the same error, so it stopped before another attempt.",
      upstream: null,
    });
  });

  it("falls back to the raw reason and to null", () => {
    expect(blockedNote("some_new_reason")?.text).toBe("some new reason");
    expect(blockedNote(null)).toBeNull();
  });
});
