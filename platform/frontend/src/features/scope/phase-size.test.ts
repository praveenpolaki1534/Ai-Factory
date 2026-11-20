import { describe, expect, it } from "vitest";

import { MAX_PHASE_FEATURES, phaseCount, phaseSizeNote } from "@/features/scope/scope-totals";

describe("phase size", () => {
  it("shows a phase's feature count and flags one over the cap", () => {
    expect(MAX_PHASE_FEATURES).toBe(25);
    expect(phaseCount(1)).toBe("1 feature");
    expect(phaseCount(25)).toBe("25 features");
    expect(phaseCount(31)).toBe("31 features (over 25)");
    expect(phaseSizeNote(25)).toBeNull();
    expect(phaseSizeNote(26)).toMatch(/^More than the 25 features the platform proposes/);
  });
});
