import { describe, expect, it } from "vitest";

import { doingText } from "@/features/office/robot-state";

describe("what a working agent is on", () => {
  it("keeps words that already name the file", () => {
    expect(doingText("Editing cart.py", "app/cart.py")).toBe("Editing cart.py");
  });

  it("adds the file the agent last touched to generic words", () => {
    expect(doingText("Running the tests", "tests/test_cart.py")).toBe(
      "Running the tests · test_cart.py",
    );
    expect(doingText("Working", "src\\api\\orders.ts")).toBe("Working · orders.ts");
  });

  it("shows the words alone without a file", () => {
    expect(doingText("Thinking", null)).toBe("Thinking");
    expect(doingText("Thinking", "")).toBe("Thinking");
  });
});
