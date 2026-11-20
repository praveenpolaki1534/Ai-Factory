import type { GateResult, TestRun } from "@/api/contract";
import type { Tone } from "@/components/status";

/** Test run / test result status → badge. */
export function testStatusTone(status: string): { tone: Tone; label: string } {
  switch (status) {
    case "queued":
    case "pending":
      return { tone: "idle", label: "Queued" };
    case "running":
      return { tone: "busy", label: "Running" };
    case "passed":
    case "pass":
    case "succeeded":
      return { tone: "ok", label: "Passed" };
    case "failed":
    case "fail":
      return { tone: "fail", label: "Failed" };
    case "error":
    case "errored":
      return { tone: "fail", label: "Error" };
    case "skipped":
      return { tone: "idle", label: "Skipped" };
    case "cancelled":
      return { tone: "idle", label: "Cancelled" };
    case "timed_out":
      return { tone: "fail", label: "Timed out" };
    default:
      return { tone: "idle", label: status.replace(/_/g, " ") };
  }
}

/** Gate status (08 §B3) → badge. A gate never "passes" without evidence; unknown stays neutral. */
export function gateStatusTone(status: string): { tone: Tone; label: string } {
  switch (status) {
    case "pass":
    case "passed":
      return { tone: "ok", label: "Pass" };
    case "fail":
    case "failed":
      return { tone: "fail", label: "Fail" };
    case "warn":
    case "warning":
      return { tone: "warn", label: "Warn" };
    case "running":
      return { tone: "busy", label: "Running" };
    case "skipped":
    case "not_applicable":
      return { tone: "idle", label: "Skipped" };
    case "error":
      return { tone: "fail", label: "Error" };
    default:
      return { tone: "idle", label: status.replace(/_/g, " ") };
  }
}

function passedOf(run: TestRun): number | null {
  if (run.tests_passed !== null) return run.tests_passed;
  if (run.tests_total === null || run.tests_failed === null) return null;
  return Math.max(0, run.tests_total - run.tests_failed - (run.tests_skipped ?? 0));
}

export interface TestSummary {
  /** Latest finished run per suite kind. */
  latest: TestRun[];
  passed: number;
  failed: number;
  executed: number;
  /** Passed / (passed + failed) over `latest`; null when no counts were reported. */
  passRate: number | null;
  /** Line coverage of the newest run that reported it. */
  coverage: { pct: number; suite: string } | null;
}

const FINISHED: ReadonlySet<string> = new Set([
  "passed",
  "failed",
  "error",
  "succeeded",
  "timed_out",
  "pass",
  "fail",
]);

/** Computed only from reported totals, never estimated (08 §B6). */
export function summarize(runs: TestRun[]): TestSummary {
  const newestFirst = [...runs].sort((a, b) => b.created_at.localeCompare(a.created_at));
  const bySuite = new Map<string, TestRun>();
  for (const run of newestFirst) {
    if (!FINISHED.has(run.status)) continue;
    if (!bySuite.has(run.suite_kind)) bySuite.set(run.suite_kind, run);
  }
  const latest = [...bySuite.values()];
  let passed = 0;
  let failed = 0;
  let counted = false;
  for (const run of latest) {
    const p = passedOf(run);
    if (p === null || run.tests_failed === null) continue;
    counted = true;
    passed += p;
    failed += run.tests_failed;
  }
  const executed = passed + failed;
  const withCoverage = newestFirst.find((r) => r.coverage_line_pct !== null);
  return {
    latest,
    passed,
    failed,
    executed,
    passRate: counted && executed > 0 ? passed / executed : null,
    coverage:
      withCoverage?.coverage_line_pct !== undefined && withCoverage.coverage_line_pct !== null
        ? { pct: withCoverage.coverage_line_pct, suite: withCoverage.suite_kind }
        : null,
  };
}

/** Latest result per gate type, newest first. */
export function latestGates(gates: GateResult[]): GateResult[] {
  const byType = new Map<string, GateResult>();
  for (const gate of [...gates].sort((a, b) => b.created_at.localeCompare(a.created_at))) {
    if (!byType.has(gate.gate_type)) byType.set(gate.gate_type, gate);
  }
  return [...byType.values()];
}

/**
 * The suites `POST /tests/run` accepts. `unit` runs the unit tests of every stack, the frontend's
 * included; end-to-end suites are not served yet, so they are not offered. `accessibility` and
 * `performance` audit the built web app in a browser (one audit for both); their results are
 * gates, listed with the others.
 */
export const SUITES = [
  { id: "unit", label: "Unit", hint: "Unit tests of the backend and the frontend" },
  { id: "api", label: "API", hint: "Tests in tests/api, against the started server" },
  { id: "integration", label: "Integration", hint: "Tests in tests/integration" },
  {
    id: "accessibility",
    label: "Accessibility",
    hint: "axe-core on the web app's main pages, signed in; critical violations fail",
  },
  {
    id: "performance",
    label: "Performance",
    hint: "Load timings, LCP, layout shift and JS/CSS size of the main pages; warnings only",
  },
] as const;

export type SuiteId = (typeof SUITES)[number]["id"];
