import { describe, expect, it } from "vitest";

import { applyTheme, readTheme } from "@/lib/theme";

describe("theme", () => {
  it("persists an explicit choice and clears it for system", () => {
    const root = document.createElement("html");
    applyTheme("dark", root);
    expect(root.getAttribute("data-theme")).toBe("dark");
    expect(readTheme()).toBe("dark");
    applyTheme("system", root);
    expect(root.hasAttribute("data-theme")).toBe(false);
    expect(readTheme()).toBe("system");
  });
});
