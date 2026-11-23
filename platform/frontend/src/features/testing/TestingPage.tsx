import { useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, FlaskConical, Loader2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router";

import type { GateResult, TestRun } from "@/api/contract";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Card, Select } from "@/components/ui/field";
import { useExecution } from "@/features/execution/store";
import { canEditProject } from "@/features/preview/queries";
import { useProject } from "@/features/projects/queries";
import { FindingsSection } from "@/features/testing/FindingsSection";
import { GateBlockers } from "@/features/testing/GateBlockers";
import { useFailedResults, useGates, useRunTests, useTestRuns } from "@/features/testing/queries";
import {
  gateStatusTone,
  latestGates,
  type SuiteId,
  SUITES,
  summarize,
  testStatusTone,
} from "@/features/testing/test-status";
import { formatCount, formatDateTime, formatDuration, percent } from "@/lib/format";
import { cn } from "@/lib/utils";

/** `/projects/:projectId/tests`: test runs, failures and quality gates. */
export function TestingPage() {
  const { projectId = "" } = useParams();
  return <TestingView key={projectId} projectId={projectId} />;
}

/** Refetch when the event stream reports test or gate activity (skips the initial render). */
function useRefetchOnLive(projectId: string) {
  const client = useQueryClient();
  const tests = useExecution((s) => s.tests);
  const gates = useExecution((s) => s.gates);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    void client.invalidateQueries({ queryKey: ["project", projectId, "tests"] });
    void client.invalidateQueries({ queryKey: ["project", projectId, "gates"] });
  }, [client, projectId, tests, gates]);
}

function TestingView({ projectId }: { projectId: string }) {
  useRefetchOnLive(projectId);
  const project = useProject(projectId);
  const [suite, setSuite] = useState("all");
  const [status, setStatus] = useState("all");
  const runs = useTestRuns(projectId, suite, status);
  const gates = useGates(projectId);
  const items = runs.query.data?.items ?? [];
  const summary = summarize(items);

  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-6xl space-y-6 p-4 md:p-6">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold md:text-[1.75rem]">Testing Center</h1>
            <p className="text-sm text-muted-foreground">
              Test runs and quality gates for this project. Figures come from reported results only.
            </p>
          </div>
          <RunTests projectId={projectId} canEdit={canEditProject(project.data?.my_role)} />
        </header>

        {runs.available === "missing" ? (
          <WaitingOnBackend
            operation="GET /api/v1/projects/{project_id}/tests"
            feature="Test results"
            phase="P3–P4"
          />
        ) : runs.query.isPending ? (
          <div className="grid gap-4 sm:grid-cols-3">
            <Skeleton className="h-24" />
            <Skeleton className="h-24" />
            <Skeleton className="h-24" />
          </div>
        ) : runs.query.isError ? (
          <ProblemAlert error={runs.query.error} onRetry={() => void runs.query.refetch()} />
        ) : (
          <section aria-label="Test summary" className="grid gap-4 sm:grid-cols-3">
            <Metric
              label="Pass rate"
              value={summary.passRate === null ? "–" : percent(summary.passRate, 1)}
              detail={
                summary.passRate === null
                  ? "No finished run reported totals yet"
                  : `${formatCount(summary.passed)} of ${formatCount(summary.executed)} tests, latest run per suite`
              }
            />
            <Metric
              label="Failed tests"
              value={summary.passRate === null ? "–" : formatCount(summary.failed)}
              detail={
                summary.latest.length === 0
                  ? "No finished runs"
                  : `Across ${String(summary.latest.length)} suite${summary.latest.length === 1 ? "" : "s"}`
              }
              tone={summary.failed > 0 ? "fail" : undefined}
            />
            <Metric
              label="Line coverage"
              value={summary.coverage ? `${summary.coverage.pct.toFixed(1)}%` : "–"}
              detail={
                summary.coverage
                  ? `Latest ${summary.coverage.suite} run`
                  : "No run reported coverage"
              }
            />
          </section>
        )}

        <GatesSection projectId={projectId} available={gates.available} query={gates.query} />

        <FindingsSection projectId={projectId} />

        <section className="space-y-3">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <h2 className="text-lg font-semibold">Test runs</h2>
            <div className="flex flex-wrap gap-2">
              <label className="flex items-center gap-1.5 text-sm">
                <span className="text-muted-foreground">Suite</span>
                <Select
                  className="w-auto"
                  value={suite}
                  onChange={(e) => {
                    setSuite(e.target.value);
                  }}
                >
                  <option value="all">All suites</option>
                  {SUITES.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.label}
                    </option>
                  ))}
                </Select>
              </label>
              <label className="flex items-center gap-1.5 text-sm">
                <span className="text-muted-foreground">Status</span>
                <Select
                  className="w-auto"
                  value={status}
                  onChange={(e) => {
                    setStatus(e.target.value);
                  }}
                >
                  <option value="all">Any status</option>
                  <option value="running">Running</option>
                  <option value="passed">Passed</option>
                  <option value="failed">Failed</option>
                  <option value="error">Error</option>
                </Select>
              </label>
            </div>
          </div>
          {runs.available === "missing" ? null : runs.query.isSuccess && items.length === 0 ? (
            <EmptyState title="No test runs yet">
              The Test Engineer runs suites during a factory run, and you can start them here with
              Run tests.
            </EmptyState>
          ) : runs.query.isSuccess ? (
            <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
              {items.map((run) => (
                <TestRunRow key={run.id} projectId={projectId} run={run} />
              ))}
            </ul>
          ) : null}
        </section>
      </div>
    </div>
  );
}

function Metric({
  label,
  value,
  detail,
  tone,
}: {
  label: string;
  value: string;
  detail: string;
  tone?: "fail" | undefined;
}) {
  return (
    <Card aria-label={label} className="p-4">
      <p className="text-sm text-muted-foreground">{label}</p>
      <p
        className={cn("tabular mt-1 text-3xl font-semibold", tone === "fail" && "text-destructive")}
      >
        {value}
      </p>
      <p className="mt-1 text-xs text-muted-foreground">{detail}</p>
    </Card>
  );
}

function GatesSection({
  projectId,
  available,
  query,
}: {
  projectId: string;
  available: ReturnType<typeof useGates>["available"];
  query: ReturnType<typeof useGates>["query"];
}) {
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-semibold">Quality gates</h2>
      {available === "missing" ? (
        <WaitingOnBackend
          compact
          operation="GET /api/v1/projects/{project_id}/gates"
          feature="Quality gate results"
          phase="P3–P4"
        />
      ) : query.isPending ? (
        <Skeleton className="h-24" />
      ) : query.isError ? (
        <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
      ) : query.data.items.length === 0 ? (
        <p className="text-sm text-muted-foreground">No gate has run for the latest run yet.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border bg-card">
          <table className="w-full text-sm">
            <thead className="text-left text-muted-foreground">
              <tr className="border-b border-border">
                <th scope="col" className="px-4 py-2 font-medium">
                  Gate
                </th>
                <th scope="col" className="px-4 py-2 font-medium">
                  Result
                </th>
                <th scope="col" className="px-4 py-2 font-medium">
                  Blocking
                </th>
                <th scope="col" className="px-4 py-2 font-medium">
                  Blockers
                </th>
                <th scope="col" className="px-4 py-2 font-medium">
                  Checked
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {latestGates(query.data.items).map((gate) => (
                <GateRow key={gate.id} projectId={projectId} gate={gate} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/** One gate's latest result; opening it shows the blockers of that stored result. */
function GateRow({ projectId, gate }: { projectId: string; gate: GateResult }) {
  const [open, setOpen] = useState(false);
  const name = gate.gate_type.replace(/_/g, " ");
  return (
    <>
      <tr>
        <td className="px-4 py-2 capitalize">
          <button
            type="button"
            aria-expanded={open}
            title={open ? `Hide the blockers of ${name}` : `Show the blockers of ${name}`}
            onClick={() => {
              setOpen((v) => !v);
            }}
            className="-mx-1 flex items-center gap-1.5 rounded px-1 text-left capitalize hover:bg-muted/60"
          >
            {open ? (
              <ChevronDown aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
            ) : (
              <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
            )}
            {name}
          </button>
        </td>
        <td className="px-4 py-2">
          <StatusBadge {...gateStatusTone(gate.status)} />
        </td>
        <td className="px-4 py-2">{gate.blocking ? "Yes" : "No"}</td>
        <td className="tabular px-4 py-2">{gate.blockers_count}</td>
        <td className="px-4 py-2 text-muted-foreground">{formatDateTime(gate.created_at)}</td>
      </tr>
      {open ? (
        <tr>
          <td colSpan={5} className="bg-muted/40 px-4 py-3">
            <GateBlockers projectId={projectId} gateId={gate.id} />
          </td>
        </tr>
      ) : null}
    </>
  );
}

function TestRunRow({ projectId, run }: { projectId: string; run: TestRun }) {
  const [open, setOpen] = useState(false);
  const failed = (run.tests_failed ?? 0) > 0;
  const passed =
    run.tests_passed ??
    (run.tests_total !== null && run.tests_failed !== null
      ? run.tests_total - run.tests_failed - (run.tests_skipped ?? 0)
      : null);
  return (
    <li>
      <button
        type="button"
        aria-expanded={open}
        disabled={!failed}
        onClick={() => {
          setOpen((v) => !v);
        }}
        className="flex w-full flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3 text-left text-sm enabled:hover:bg-muted/60"
      >
        {failed ? (
          open ? (
            <ChevronDown aria-hidden="true" className="size-4 text-muted-foreground" />
          ) : (
            <ChevronRight aria-hidden="true" className="size-4 text-muted-foreground" />
          )
        ) : (
          <span className="size-4" />
        )}
        <span className="min-w-28 font-medium capitalize">{run.suite_kind.replace(/_/g, " ")}</span>
        {run.is_baseline ? (
          <span
            className="rounded bg-muted px-1.5 py-0.5 text-xs text-muted-foreground"
            title="Recorded on the untouched code before any change; the regression check compares later runs with it"
          >
            Baseline
          </span>
        ) : null}
        <StatusBadge {...testStatusTone(run.status)} />
        <span className="tabular text-muted-foreground">
          {passed === null ? "–" : formatCount(passed)} passed ·{" "}
          {run.tests_failed === null ? "–" : formatCount(run.tests_failed)} failed
          {run.tests_total === null ? "" : ` of ${formatCount(run.tests_total)}`}
        </span>
        {run.coverage_line_pct === null ? null : (
          <span className="tabular text-muted-foreground">
            {run.coverage_line_pct.toFixed(1)}% lines
          </span>
        )}
        {run.framework ? <span className="text-muted-foreground">{run.framework}</span> : null}
        <span className="ml-auto flex items-center gap-3 text-muted-foreground">
          {run.duration_ms ? (
            <span className="tabular">{formatDuration(run.duration_ms / 1000)}</span>
          ) : null}
          <span>{formatDateTime(run.created_at)}</span>
        </span>
      </button>
      {open ? <FailedResults projectId={projectId} testRunId={run.id} /> : null}
    </li>
  );
}

function FailedResults({ projectId, testRunId }: { projectId: string; testRunId: string }) {
  const results = useFailedResults(projectId, testRunId);
  if (results.available === "missing") {
    return (
      <div className="px-11 pb-3">
        <WaitingOnBackend
          compact
          operation="GET /api/v1/projects/{project_id}/tests/{test_run_id}/results"
          feature="Failed test details"
          phase="P4"
        />
      </div>
    );
  }
  if (results.query.isPending) {
    return (
      <p className="flex items-center gap-2 px-11 pb-3 text-sm text-muted-foreground">
        <Loader2 aria-hidden="true" className="size-4 animate-spin" /> Loading failures…
      </p>
    );
  }
  if (results.query.isError) {
    return (
      <div className="px-11 pb-3">
        <ProblemAlert error={results.query.error} onRetry={() => void results.query.refetch()} />
      </div>
    );
  }
  const items = results.query.data.items;
  return (
    <ul className="space-y-2 bg-muted/40 px-11 py-3 text-sm">
      {items.length === 0 ? (
        <li className="text-muted-foreground">The report lists no individual failures.</li>
      ) : null}
      {items.map((result) => (
        <li key={result.id} className="rounded-md border border-border bg-card p-3">
          <p className="flex flex-wrap items-center gap-2">
            <StatusBadge {...testStatusTone(result.status)} />
            <span className="font-mono text-xs break-all">{result.test_id}</span>
            {result.duration_ms === null ? null : (
              <span className="tabular ml-auto text-xs text-muted-foreground">
                {formatDuration(result.duration_ms / 1000)}
              </span>
            )}
          </p>
          {result.failure_message ? (
            <pre className="ide-scroll mt-2 max-h-48 overflow-auto rounded bg-ide-bg p-2 font-mono text-xs whitespace-pre-wrap text-ide-foreground">
              {result.failure_message}
            </pre>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

function RunTests({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
  const run = useRunTests(projectId);
  const [suites, setSuites] = useState<SuiteId[]>(["unit", "api"]);
  if (run.available === "missing") {
    return (
      <WaitingOnBackend
        compact
        operation="POST /api/v1/projects/{project_id}/tests/run"
        feature="Running tests on demand"
        phase="P4"
      />
    );
  }
  const reason = canEdit ? null : "Only project editors and maintainers can run tests";
  return (
    <form
      aria-label="Run tests"
      className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-card px-3 py-2"
      onSubmit={(event) => {
        event.preventDefault();
        run.mutation.mutate(suites, {
          onSuccess: (created) => {
            toast.ok("Tests started", `Test run #${String(created.run_no)} is queued.`);
          },
          onError: (error) => {
            toast.error("Could not start the tests", error);
          },
        });
      }}
    >
      <fieldset className="flex flex-wrap items-center gap-3">
        <legend className="sr-only">Suites</legend>
        {SUITES.map((s) => (
          <label key={s.id} className="flex items-center gap-1.5 text-sm" title={s.hint}>
            <input
              type="checkbox"
              checked={suites.includes(s.id)}
              disabled={reason !== null}
              onChange={(e) => {
                setSuites((current) =>
                  e.target.checked ? [...current, s.id] : current.filter((x) => x !== s.id),
                );
              }}
              className="size-4 accent-[var(--accent)]"
            />
            {s.label}
          </label>
        ))}
      </fieldset>
      <Button
        type="submit"
        size="sm"
        disabled={reason !== null || suites.length === 0 || run.mutation.isPending}
        title={
          reason ??
          (suites.length === 0
            ? "Pick at least one suite"
            : "Run the selected suites against the current code")
        }
        className="bg-accent text-accent-foreground hover:bg-accent/90"
      >
        {run.mutation.isPending ? (
          <Loader2 aria-hidden="true" className="size-4 animate-spin" />
        ) : (
          <FlaskConical aria-hidden="true" className="size-4" />
        )}
        Run tests
      </Button>
    </form>
  );
}
