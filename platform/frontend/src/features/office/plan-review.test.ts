import { describe, expect, it } from "vitest";

import { planReview, planReviewLine } from "@/features/office/plan-review";

describe("plan review", () => {
  it("is nothing when the run carries no review", () => {
    expect(planReview(undefined)).toBeNull();
    expect(planReview("reviewed")).toBeNull();
    const empty = planReview({});
    expect(empty).not.toBeNull();
    // A review that measured nothing claims nothing.
    expect(empty && planReviewLine(empty)).toBeNull();
  });

  it("counts what the review found, without the detail", () => {
    const review = planReview({
      features_without_tests: ["Checkout", "Refunds"],
      tasks_without_gates: ["docs.readme"],
      longest_chain: 7,
      failure_modes: [
        { feature: "Checkout", mode: "payment provider times out", handled: false },
        { feature: "Checkout", mode: "cart is empty", handled: true },
        { mode: "no feature named" },
        { handled: true },
        "not a mode",
      ],
    });
    expect(review?.failureModes).toHaveLength(3);
    expect(review && planReviewLine(review)).toEqual({
      text:
        "2 features without tests · 1 task without a gate · longest chain 7 tasks · " +
        "3 failure modes, 1 not handled",
      clean: false,
    });
  });

  it("reads a clean review as clean and leaves out what was not measured", () => {
    const review = planReview({ features_without_tests: [], longest_chain: 1 });
    expect(review?.tasksWithoutGates).toBeNull();
    expect(review && planReviewLine(review)).toEqual({
      text: "0 features without tests · longest chain 1 task",
      clean: true,
    });
  });
});
