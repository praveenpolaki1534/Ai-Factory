import { describe, expect, it } from "vitest";

import { formatUsd, percentOf } from "@/lib/money";

describe("money", () => {
  it("formats six-place decimal strings without float rounding", () => {
    expect(formatUsd("4.000000")).toBe("$4.00");
    expect(formatUsd("0.125000")).toBe("$0.125");
    expect(formatUsd("0.000800")).toBe("$0.0008");
    expect(formatUsd("25")).toBe("$25.00");
    expect(formatUsd("-1.500000")).toBe("-$1.50");
    expect(formatUsd(null)).toBe("–");
  });

  it("computes the share of a limit", () => {
    expect(percentOf("9.500000", "10.000000")).toBe(95);
    expect(percentOf("12", "10")).toBe(100);
    expect(percentOf("1", null)).toBeNull();
    expect(percentOf("0", "0")).toBe(100);
  });
});
