import { describe, expect, it } from "vitest";

import { formatDateTime, formatRelative } from "@/lib/format";

const NOW = Date.parse("2026-11-23T10:00:00Z");
const at = (seconds: number) => new Date(NOW + seconds * 1000).toISOString();

describe("formatRelative", () => {
  it("says how long ago", () => {
    expect(formatRelative(at(-10), NOW)).toBe("just now");
    expect(formatRelative(at(-4 * 60), NOW)).toBe("4 min ago");
    expect(formatRelative(at(-3 * 3600), NOW)).toBe("3 h ago");
    expect(formatRelative(at(-3 * 86_400), NOW)).toBe(formatDateTime(at(-3 * 86_400)));
  });

  it("says how far ahead: an approval due in a week does not expire just now", () => {
    expect(formatRelative(at(20), NOW)).toBe("just now"); // a server clock a little ahead
    expect(formatRelative(at(12 * 60), NOW)).toBe("in 12 min");
    expect(formatRelative(at(5 * 3600), NOW)).toBe("in 5 h");
    const week = at(7 * 86_400);
    expect(formatRelative(week, NOW)).toBe(formatDateTime(week));
    expect(formatRelative(week, NOW)).not.toBe("just now");
  });

  it("has nothing to say without a time", () => {
    expect(formatRelative(null, NOW)).toBe("–");
    expect(formatRelative("not a date", NOW)).toBe("–");
  });
});
