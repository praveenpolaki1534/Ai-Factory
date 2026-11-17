import { describe, expect, it } from "vitest";

import {
  estimateText,
  forecastText,
  isEstimate,
  type RunEstimate,
} from "@/features/execution/estimate";

const ESTIMATE: RunEstimate = {
  p25_usd: "5.2",
  p50_usd: "7.10",
  p75_usd: "9.80",
  basis: "history",
  tasks: 37,
  samples: 120,
};

describe("run estimate", () => {
  it("shows the range, the typical figure and where it comes from", () => {
    expect(estimateText(ESTIMATE)).toEqual({
      range: "$5.20–$9.80",
      detail: "typically $7.10, from what 120 finished tasks cost",
    });
    expect(estimateText({ ...ESTIMATE, basis: "defaults", samples: 0 }).detail).toBe(
      "typically $7.10, from default figures: too few finished tasks to learn from yet",
    );
  });

  it("accepts only the served shape", () => {
    expect(isEstimate(ESTIMATE)).toBe(true);
    expect(isEstimate(null)).toBe(false);
    expect(isEstimate({ p50_usd: 7 })).toBe(false);
  });

  it("says where an active run is heading", () => {
    expect(
      forecastText({
        p25_usd: "6.9",
        p50_usd: "7.6",
        p75_usd: "8.4",
        remaining_tasks: 1,
        basis: "run",
      }),
    ).toEqual({ range: "$6.90–$8.40", detail: "1 task left, at this run's average so far" });
    expect(
      forecastText({
        p25_usd: "3",
        p50_usd: "3",
        p75_usd: "3",
        remaining_tasks: 0,
        basis: "plan",
      }).range,
    ).toBe("$3.00");
  });
});
