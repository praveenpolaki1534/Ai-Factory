import { describe, expect, it } from "vitest";

import { doingLabel } from "./derive";

const call = (tool: string, summary: string) => ({ tool, summary });

describe("doingLabel", () => {
  it("names the file an agent writes, edits or reads", () => {
    expect(doingLabel(call("fs.write_new", "fs.write_new frontend/src/pages/Home.tsx"))).toBe(
      "Writing Home.tsx",
    );
    expect(doingLabel(call("fs.apply_patch", "fs.apply_patch app/cart.py"))).toBe(
      "Editing cart.py",
    );
    expect(doingLabel(call("fs.read", "fs.read app/cart.py"))).toBe("Reading cart.py");
  });

  it("tells tests, build checks and installs apart", () => {
    expect(doingLabel(call("exec.run", "exec.run npx vitest run"))).toBe("Running the tests");
    expect(doingLabel(call("exec.run", "exec.run node node_modules/typescript/bin/tsc"))).toBe(
      "Checking the build",
    );
    expect(doingLabel(call("exec.run", "exec.run npm install"))).toBe("Installing dependencies");
    expect(doingLabel(call("exec.run", "exec.run ls"))).toBe("Running a command");
    expect(doingLabel(call("e2e.run", "e2e.run"))).toBe("Testing in a browser");
  });

  it("covers the other tools and keeps the label short", () => {
    expect(doingLabel(call("task.report", "task.report"))).toBe("Writing its report");
    expect(doingLabel(call("git.diff", "git.diff"))).toBe("Checking its changes");
    expect(doingLabel(call("context.get_spec", "context.get_spec"))).toBe(
      "Reading the project brief",
    );
    const long = doingLabel(call("fs.write_new", `fs.write_new src/${"a".repeat(60)}.tsx`));
    expect(long?.length).toBe(34);
    expect(doingLabel(null)).toBeNull();
    expect(doingLabel(call("unknown.tool", "unknown.tool"))).toBeNull();
  });
});
