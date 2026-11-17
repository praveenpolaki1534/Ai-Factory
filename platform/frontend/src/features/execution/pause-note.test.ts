import { describe, expect, it } from "vitest";

import type { Run } from "@/api/contract";

import { pauseNote } from "./pause-note";

function paused(limit: Record<string, unknown>): Run {
  return {
    status: "paused",
    paused_reason: "provider_quota",
    summary: { paused_limit: { reason: "provider_quota", ...limit } },
  } as unknown as Run;
}

describe("pauseNote for a usage limit", () => {
  it("says the run resumes by itself when the reset time is known", () => {
    const note = pauseNote(paused({ message: "limit", resets_at: "2026-11-17T09:50:00+00:00" }));
    expect(note?.short).toMatch(/^Usage limit reached · resumes /);
    expect(note?.detail).toContain("resumes by itself");
    expect(note?.detail).toContain("another account");
  });

  it("asks for a manual resume when the provider gave no reset time", () => {
    const note = pauseNote(paused({ message: "You have reached your usage limits." }));
    expect(note?.short).toBe("AI provider usage limit reached");
    expect(note?.detail).toContain("then resume");
  });
});
