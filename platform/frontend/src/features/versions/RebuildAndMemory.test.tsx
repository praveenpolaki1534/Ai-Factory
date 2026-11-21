import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { MemoryChanges } from "@/features/versions/MemoryChanges";
import { RebuildCheck } from "@/features/versions/RebuildCheck";
import { rebuildPending } from "@/features/versions/types";

describe("the export-rebuild check", () => {
  it("says a ZIP builds on its own, with the gates that ran", () => {
    render(
      <RebuildCheck
        rebuild={{
          status: "passed",
          gates: [
            { gate_type: "compile", status: "pass", reason: null },
            { gate_type: "backend_start", status: "pass", reason: null },
            { gate_type: "frontend_start", status: "not_run", reason: "no frontend" },
          ],
          reason: null,
          checked_at: "2026-11-21T10:00:00.000Z",
        }}
      />,
    );
    const check = screen.getByLabelText("Rebuild check");
    expect(within(check).getByText("builds and starts on its own")).toBeVisible();
    expect(within(check).getByText("compile: pass")).toBeVisible();
    expect(within(check).getByText("backend_start: pass")).toBeVisible();
    expect(within(check).queryByText(/frontend_start/)).toBeNull(); // did not apply
  });

  it("names the gate that failed and why", () => {
    render(
      <RebuildCheck
        rebuild={{
          status: "failed",
          gates: [{ gate_type: "compile", status: "fail", reason: "SyntaxError in app/main.py" }],
          reason: "compile failed",
          checked_at: "2026-11-21T10:00:00.000Z",
        }}
      />,
    );
    expect(screen.getByText("does not build on its own")).toBeVisible();
    expect(screen.getByText("compile: SyntaxError in app/main.py")).toBeVisible();
    expect(screen.getByText("compile failed")).toBeVisible();
  });

  it("is polled until it has finished, and not shown before it exists", () => {
    expect(rebuildPending({ status: "queued" })).toBe(true);
    expect(rebuildPending({ status: "running" })).toBe(true);
    expect(rebuildPending({ status: "passed" })).toBe(false);
    expect(rebuildPending(null)).toBe(false);
    const { container } = render(<RebuildCheck rebuild={null} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("memory differences between checkpoints", () => {
  it("counts the changes and shows each one's before and after", () => {
    render(
      <MemoryChanges
        memory={{
          added: 1,
          removed: 0,
          changed: 1,
          unchanged: 5,
          truncated: false,
          changes: [
            {
              kind: "convention",
              scope_key: "naming",
              status: "changed",
              before: { id: "a", version: 1, content: "camelCase", content_truncated: false },
              after: { id: "b", version: 2, content: "snake_case", content_truncated: false },
            },
            {
              kind: "decision",
              scope_key: "",
              status: "added",
              before: null,
              after: { id: "c", version: 1, content: "Use PostgreSQL.", content_truncated: true },
            },
          ],
        }}
      />,
    );
    const section = screen.getByRole("region", { name: "Memory changes" });
    expect(within(section).getByText(/1 added, 1 changed, 0 removed/)).toBeVisible();
    fireEvent.click(within(section).getByText("convention · naming"));
    expect(within(section).getByText("Before (v1)")).toBeVisible();
    expect(within(section).getByText("camelCase")).toBeVisible();
    expect(within(section).getByText("snake_case")).toBeVisible();
    expect(within(section).getByText("added")).toBeVisible();
  });

  it("says when a side's memory is not recorded", () => {
    render(<MemoryChanges memory={null} />);
    expect(screen.getByText(/cannot be compared/)).toBeVisible();
  });
});
