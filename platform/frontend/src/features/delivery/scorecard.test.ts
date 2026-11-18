import { describe, expect, it } from "vitest";

import {
  areaChecks,
  fixRequest,
  MAX_REQUEST_CHARS,
  PLACES_PER_FINDING,
  type ScoreArea,
  type ScoreCheck,
  scoreTone,
  toImprove,
} from "@/features/delivery/scorecard";

function check(id: string, status: ScoreCheck["status"], weight = 2, files = 1): ScoreCheck {
  return {
    id,
    label: `Check ${id}`,
    weight,
    status,
    detail: `Detail of ${id}.`,
    fix: status === "pass" ? "" : `Fix ${id}.`,
    evidence: Array.from({ length: files }, (_, i) => ({ file: `app/${id}.py`, line: i + 1 })),
  };
}

function area(key: string, checks: ScoreCheck[]): ScoreArea {
  return { key, label: `${key.charAt(0).toUpperCase()}${key.slice(1)}`, score: 7, checks };
}

describe("the readiness scorecard", () => {
  it("colours 8 and above as production shape, under 6 as a risk", () => {
    expect([10, 8, 7.9, 6, 5.9, 0].map(scoreTone)).toEqual([
      "ok",
      "ok",
      "warn",
      "warn",
      "fail",
      "fail",
    ]);
  });

  it("lists what to fix with failures first, the heaviest first", () => {
    const security = area("security", [check("xss", "warn", 3), check("secrets", "pass", 3)]);
    const delivery = area("delivery", [check("ci", "fail", 1), check("workers", "fail", 3)]);
    expect(toImprove([security, delivery]).map((f) => f.check.id)).toEqual([
      "workers",
      "ci",
      "xss",
    ]);
    // An area shows every check, passes last.
    expect(areaChecks(security).map((f) => f.check.id)).toEqual(["xss", "secrets"]);
  });

  it("writes a change request with what failed, how to fix it and where", () => {
    const findings = toImprove([area("security", [check("xss", "fail", 3, 7)])]);
    const text = fixRequest(findings, { version_no: 4 });
    expect(text).toContain("readiness scorecard of version 4");
    expect(text).toContain("1. Security, Check xss (failing): Detail of xss.");
    expect(text).toContain("   Fix: Fix xss.");
    const places = Array.from(
      { length: PLACES_PER_FINDING },
      (_, i) => `app/xss.py:${String(i + 1)}`,
    );
    expect(text).toContain(`   Where: ${places.join(", ")}, and 2 more places`);
  });

  it("counts the findings that do not fit instead of cutting one in half", () => {
    const long = (id: string) => ({ ...check(id, "fail"), detail: "x".repeat(3000) });
    const findings = toImprove([area("quality", ["a", "b", "c", "d", "e"].map(long))]);
    const text = fixRequest(findings, { version_no: null });
    expect(text.length).toBeLessThanOrEqual(MAX_REQUEST_CHARS + 200);
    expect(text).toContain("of the current version");
    expect(text).toMatch(/\d more findings are on the scorecard/);
    expect(text).not.toContain("5. Quality");
  });
});
