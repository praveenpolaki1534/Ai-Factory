import { Check, X } from "lucide-react";
import { Fragment, useState } from "react";

import { isRecord } from "@/api/client";
import { ApiProblem } from "@/api/http";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Input, Textarea } from "@/components/ui/field";
import { RobotAvatar } from "@/features/agents/RobotAvatar";
import { humanize, roleInfo } from "@/features/execution/roles";
import { type Approval, canDecide, useApprove, useReject } from "@/features/inbox/queries";
import { type PlanReview, planReview, planReviewLine } from "@/features/office/plan-review";
import { MODERNIZE_OPERATIONS } from "@/features/projects/creation/stacks";
import { formatRelative } from "@/lib/format";
import { formatUsd } from "@/lib/money";
import { cn } from "@/lib/utils";

const KIND_LABEL: Record<string, string> = {
  plan: "Plan approval",
  budget_overrun: "Budget reached",
  destructive_db_change: "Destructive database change",
  deployment: "Deployment",
  external_side_effect: "External side effect",
  network_egress: "Network access",
  dependency_major_upgrade: "Major dependency upgrade",
  transformation: "Transformation dossier",
};

function str(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

function num(value: unknown, fallback: string): string {
  return typeof value === "number" && Number.isFinite(value) ? String(value) : fallback;
}

function records(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value) ? value.filter(isRecord) : [];
}

/** The sprint a planned task belongs to (0: the foundation), when its release is in sprints. */
function sprintOf(task: Record<string, unknown>): number | null {
  return typeof task.sprint === "number" ? task.sprint : null;
}

/** A feature built in layered sprints names what each holds (17 §5.1, E6). */
function sprintLabel(sprint: number | null, names: Record<string, unknown> = {}): string {
  if (sprint === null) return "Other tasks";
  if (sprint === 0) return "Foundation";
  const name = names[String(sprint)];
  return typeof name === "string"
    ? `Sprint ${String(sprint)}: ${name}`
    : `Sprint ${String(sprint)}`;
}

interface Props {
  projectId: string;
  approval: Approval;
  myRole: string | null;
}

/** A submitted transformation dossier (docs 18 §4.9): the strategy, what is built after the
 * migration and the differences accepted. Approving it lets the migration start. */
function TransformationDetails({ details }: { details: Record<string, unknown> }) {
  const strategy = isRecord(details.strategy) ? details.strategy : {};
  const requirements = isRecord(details.requirements) ? details.requirements : {};
  const steps = records(details.steps);
  const differences = records(details.known_differences);
  return (
    <dl className="space-y-2">
      <div>
        <dt className="font-medium">Strategy</dt>
        <dd>
          {str(strategy.name) ?? "Direct migration"}
          {str(strategy.executed_as) ? (
            <span className="block text-muted-foreground">{str(strategy.executed_as)}</span>
          ) : null}
          {str(strategy.limits) ? (
            <span className="block text-warning">Not built here: {str(strategy.limits)}</span>
          ) : null}
        </dd>
      </div>
      <div>
        <dt className="font-medium">Requirements</dt>
        <dd>
          {num(requirements.existing, "0")} existing to preserve, {num(requirements.mandatory, "0")}{" "}
          mandatory, {num(requirements.improvement, "0")} improvements,{" "}
          {num(requirements.future, "0")} left for the future
        </dd>
      </div>
      <div>
        <dt className="font-medium">After the migration</dt>
        <dd>
          {steps.length === 0 ? (
            "Nothing: the migration preserves the application as it is."
          ) : (
            <ol className="list-decimal pl-5">
              {steps.map((step) => (
                <li key={num(step.step, "0")}>
                  {str(step.name)}:{" "}
                  {Array.isArray(step.requirements) ? step.requirements.join(", ") : ""}
                </li>
              ))}
            </ol>
          )}
        </dd>
      </div>
      <div>
        <dt className="font-medium">Known differences</dt>
        <dd>
          {differences.length === 0 ? (
            "None approved."
          ) : (
            <ul className="list-disc pl-5">
              {differences.map((d) => (
                <li key={str(d.item) ?? ""}>
                  {str(d.item)} {str(d.title)}:{" "}
                  {Array.isArray(d.endpoints) ? d.endpoints.join(", ") : ""}
                </li>
              ))}
            </ul>
          )}
        </dd>
      </div>
      <p className="text-muted-foreground">
        Version {num(details.version, "?")} of the study. Read it on the Transformation page before
        deciding.
      </p>
    </dl>
  );
}

/** One pending approval with what the person is approving, and the decision (13 §2.13). */
export function ApprovalCard({ projectId, approval, myRole }: Props) {
  const approve = useApprove(projectId);
  const reject = useReject(projectId);
  const details = approval.details;
  const budget = approval.kind === "budget_overrun";
  const [note, setNote] = useState("");
  const [increase, setIncrease] = useState(() => str(details.suggested_increase_usd) ?? "");
  const allowed = canDecide(myRole, approval.required_role);
  const busy = approve.mutation.isPending || reject.mutation.isPending;
  const increaseValid = !budget || (increase.trim() !== "" && Number(increase) >= 0);
  const fieldError =
    approve.mutation.error instanceof ApiProblem
      ? approve.mutation.error.fieldErrors().increase_usd
      : undefined;

  return (
    <article
      aria-label={approval.title}
      className="flex max-h-full min-h-0 flex-col gap-3 rounded-lg border border-warning-fill/50 bg-card p-4 text-sm"
    >
      <header className="space-y-1">
        <p className="text-xs font-medium text-warning">
          {KIND_LABEL[approval.kind] ?? humanize(approval.kind)}
        </p>
        <h3 className="font-semibold">{approval.title}</h3>
        <p className="text-xs text-muted-foreground">
          Requested {formatRelative(approval.created_at)}. Needs a project {approval.required_role}.
          Expires {formatRelative(approval.expires_at)}.
        </p>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto pr-1">
        {approval.kind === "plan" ? <PlanDetails details={details} /> : null}
        {budget ? <BudgetDetails details={details} /> : null}
        {approval.kind === "destructive_db_change" ? (
          <DestructiveDbDetails details={details} />
        ) : approval.kind === "dependency_major_upgrade" ? (
          <DependencyUpgradeDetails details={details} />
        ) : approval.kind === "transformation" ? (
          <TransformationDetails details={details} />
        ) : approval.kind !== "plan" && !budget ? (
          <GenericDetails details={details} />
        ) : null}
      </div>

      {allowed ? (
        <form
          className="shrink-0 space-y-2 border-t border-border pt-3"
          onSubmit={(event) => {
            event.preventDefault();
            approve.mutation.mutate(
              {
                approval,
                note: note.trim() ? note.trim() : null,
                increaseUsd: budget ? increase.trim() : null,
              },
              {
                onSuccess: () => {
                  toast.ok("Approved", "The run continues.");
                },
                onError: (error) => {
                  toast.error("Could not approve", error);
                },
              },
            );
          }}
        >
          {budget ? (
            <label className="block space-y-1">
              <span className="font-medium">Add to the budget (USD)</span>
              <Input
                inputMode="decimal"
                value={increase}
                aria-invalid={Boolean(fieldError)}
                onChange={(e) => {
                  setIncrease(e.target.value);
                }}
              />
              {fieldError ? <span className="text-destructive">{fieldError}</span> : null}
            </label>
          ) : null}
          <label className="block space-y-1">
            <span className="font-medium">Note (optional)</span>
            <Textarea
              className="min-h-14"
              maxLength={2000}
              value={note}
              onChange={(e) => {
                setNote(e.target.value);
              }}
            />
          </label>
          <div className="flex flex-wrap gap-2">
            <Button
              type="submit"
              size="sm"
              disabled={busy || !increaseValid || approve.available === "missing"}
            >
              <Check aria-hidden="true" className="size-4" />{" "}
              {budget ? "Raise budget and continue" : "Approve"}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={busy || reject.available === "missing"}
              onClick={() => {
                reject.mutation.mutate(
                  { approval, note: note.trim() ? note.trim() : null },
                  {
                    onSuccess: () => {
                      toast.ok(
                        "Rejected",
                        budget ? "The run stays stopped." : "The run continues without it.",
                      );
                    },
                    onError: (error) => {
                      toast.error("Could not reject", error);
                    },
                  },
                );
              }}
            >
              <X aria-hidden="true" className="size-4" /> Reject
            </Button>
          </div>
        </form>
      ) : (
        <p className="text-muted-foreground">
          Only a project {approval.required_role}
          {approval.required_role === "editor" ? " or maintainer" : ""} can decide this.
        </p>
      )}
    </article>
  );
}

function PlanDetails({ details }: { details: Record<string, unknown> }) {
  if (details.replan === true) {
    const diagnosis = records(details.diagnosis);
    return (
      <div className="space-y-2">
        {str(details.summary) ? <p>{str(details.summary)}</p> : null}
        {diagnosis.length > 0 ? (
          <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
            {diagnosis.slice(0, 6).map((d, i) => (
              <li key={i}>
                {str(d.summary) ?? str(d.cause) ?? str(d.task_key) ?? JSON.stringify(d)}
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    );
  }
  const planned = records(details.tasks);
  // A release built in sprints: its tasks by sprint, the foundation first.
  const bySprint = planned.some((t) => sprintOf(t) !== null);
  const tasks = bySprint
    ? [...planned].sort((a, b) => (sprintOf(a) ?? 99) - (sprintOf(b) ?? 99))
    : planned;
  const sprints = new Set(tasks.map(sprintOf).filter((n) => n !== null && n > 0)).size;
  const notes = Array.isArray(details.notes)
    ? details.notes.filter((n): n is string => typeof n === "string")
    : [];
  return (
    <div className="space-y-2">
      <p>
        {tasks.length} task{tasks.length === 1 ? "" : "s"} in plan v{num(details.plan_version, "?")}
        {str(details.run_kind)
          ? ` for a ${humanize(str(details.run_kind) ?? "").toLowerCase()} run`
          : ""}
        {sprints > 0 ? `, in ${String(sprints)} sprint${sprints === 1 ? "" : "s"}` : ""}.
      </p>
      <ul className="max-h-48 space-y-1 overflow-y-auto rounded-md border border-border p-2">
        {tasks.map((task, i) => {
          const role = str(task.role) ?? "orchestrator";
          const sprint = sprintOf(task);
          const previous = tasks[i - 1];
          const starts = bySprint && (previous === undefined || sprintOf(previous) !== sprint);
          return (
            <Fragment key={str(task.key) ?? String(i)}>
              {starts ? (
                <li className="pt-1 text-xs font-semibold text-muted-foreground uppercase first:pt-0">
                  {sprintLabel(sprint, isRecord(details.sprint_names) ? details.sprint_names : {})}
                </li>
              ) : null}
              <li className="flex items-center gap-2">
                <RobotAvatar role={role} size={20} />
                <span className="min-w-0 flex-1 truncate" title={str(task.title) ?? undefined}>
                  {str(task.title) ?? str(task.key)}
                </span>
                <span className="shrink-0 text-xs text-muted-foreground">
                  {roleInfo(role).name}
                </span>
              </li>
            </Fragment>
          );
        })}
      </ul>
      <PlanReviewDetails review={planReview(details.plan_review)} />
      {str(details.run_kind) === "modernize" && isRecord(details.modernize) ? (
        <ModernizeDetails info={details.modernize} />
      ) : null}
      {str(details.run_kind) === "feature" && isRecord(details.feature) ? (
        <FeatureDetails info={details.feature} />
      ) : null}
      {str(details.run_kind) === "feature" && isRecord(details.fit) ? (
        <FitDetails fit={details.fit} />
      ) : null}
      {isRecord(details.impact) ? <ImpactDetails impact={details.impact} /> : null}
      {str(details.run_kind) === "migrate" ? (
        <MigrationEquivalence info={isRecord(details.equivalence) ? details.equivalence : {}} />
      ) : null}
      {notes.length > 0 ? (
        <details className="text-muted-foreground">
          <summary className="cursor-pointer text-xs font-medium">
            {notes.length} planner note{notes.length === 1 ? "" : "s"}
          </summary>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs">
            {notes.map((n, i) => (
              <li
                key={`${String(i)}-${n.slice(0, 40)}`}
                title={n.length > NOTE_MAX ? n : undefined}
              >
                {shortNote(n)}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

const NOTE_MAX = 160;
const NOTE_LISTED = 4;

/**
 * A planner note, short: one that lists task keys ("V11 docs waits for the code: a, b, c, ...")
 * names the first few and counts the rest; the whole note is the item's tooltip.
 */
function shortNote(note: string): string {
  if (note.length <= NOTE_MAX) return note;
  const colon = note.indexOf(": ");
  const items = colon > 0 ? note.slice(colon + 2).split(", ") : [];
  if (items.length > NOTE_LISTED) {
    const rest = items.length - NOTE_LISTED;
    return `${note.slice(0, colon + 2)}${items.slice(0, NOTE_LISTED).join(", ")} and ${String(rest)} more`;
  }
  return `${note.slice(0, NOTE_MAX - 1)}…`;
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

function joined(items: string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1] ?? ""}`;
}

/** A modernize plan (15 Part B): the goals, and what the untouched code passed before planning. */
/** 15 §13: how the migration's golden cases were made. Recorded on the running source, the final
 * equivalence check proves runtime behaviour; static only, approving accepts that it does not. */
function MigrationEquivalence({ info }: { info: Record<string, unknown> }) {
  const recording = isRecord(info.recording) ? info.recording : {};
  const recorded = typeof recording.recorded === "number" ? recording.recorded : 0;
  if (str(recording.status) === "recorded" && recorded > 0) {
    const disagreed = Array.isArray(recording.disagreed) ? recording.disagreed.length : 0;
    return (
      <p className="rounded-md border border-border bg-muted/40 p-2 text-xs">
        {plural(recorded, "golden case")} {recorded === 1 ? "was" : "were"} recorded on the running
        source application, on an empty migrated database; the final equivalence check replays them
        on the target. Route cases are checked against the target&apos;s API description.
        {disagreed > 0
          ? ` The source answered ${plural(disagreed, "case")} differently from what its code suggested; the recorded answer is kept.`
          : ""}
      </p>
    );
  }
  const reason = str(recording.reason);
  return (
    <p className="rounded-md border border-warning/40 bg-warning/10 p-2 text-xs">
      No golden case could be recorded on the running source application
      {reason ? ` (${reason})` : ""}, so the final equivalence check replays cases read from its
      code: routes, sign-in, missing records and list shapes. Runtime equivalence is not proven.
      Approving this plan accepts that.
    </p>
  );
}

function ModernizeDetails({ info }: { info: Record<string, unknown> }) {
  const labels = new Map<string, string>(MODERNIZE_OPERATIONS.map((op) => [op.value, op.label]));
  const goals = strings(info.operations).map((op) => labels.get(op) ?? humanize(op));
  return (
    <div className="space-y-1 rounded-md border border-border p-2 text-xs">
      <p>
        <span className="font-medium">Goals:</span> {goals.join(", ")}.
      </p>
      <BaselineSummary baseline={isRecord(info.baseline) ? info.baseline : null} />
    </div>
  );
}

/**
 * How the plan fits into an extend project's application (17 §5.1, E3), from its knowledge
 * base: what it changes and adds, what it reuses, where it joins the navigation, and the risks.
 */
function FitDetails({ fit }: { fit: Record<string, unknown> }) {
  const modules = records(fit.modules)
    .map((m) => str(m.module))
    .filter((m): m is string => m !== null);
  const places = strings(fit.new_places);
  const reuse = records(fit.reuse);
  const navigation = records(fit.navigation);
  const touches = [...strings(fit.endpoints), ...strings(fit.tables), ...strings(fit.workflows)];
  const roles = strings(fit.roles);
  const risks = strings(fit.risks);
  const code = (items: string[]) =>
    items.map((item, i) => (
      <Fragment key={item}>
        {i > 0 ? ", " : null}
        <code className="font-mono text-[11px]">{item}</code>
      </Fragment>
    ));
  return (
    <section
      aria-label="Fits into your application"
      className="space-y-1.5 rounded-md border border-border p-2 text-xs"
    >
      <p className="font-medium">Fits into your application</p>
      {modules.length > 0 ? <p>Changes {code(modules)}.</p> : null}
      {places.length > 0 ? <p>Adds {code(places)}.</p> : null}
      {reuse.length > 0 ? (
        <div>
          <p>Reuses:</p>
          <ul className="mt-0.5 flex flex-wrap gap-1">
            {reuse.map((c) => (
              <li
                key={`${str(c.name) ?? ""}-${str(c.path) ?? ""}`}
                title={`${str(c.path) ?? ""}: ${str(c.why) ?? ""}`}
                className="rounded-full border border-border px-2 py-0.5"
              >
                {str(c.name)}
                <span className="text-muted-foreground"> · {String(Number(c.used_by ?? 0))}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {navigation.length > 0 ? (
        <p>
          New screens join the navigation through{" "}
          {code(navigation.map((n) => str(n.path) ?? "").filter(Boolean))}.
        </p>
      ) : null}
      {touches.length > 0 ? <p>Works with {code(touches)}.</p> : null}
      {roles.length > 0 ? <p>Roles in the application: {code(roles)}.</p> : null}
      {risks.length > 0 ? (
        <ul className="list-disc space-y-0.5 pl-5 text-warning">
          {risks.map((r) => (
            <li key={r}>{r.replaceAll("`", "")}</li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

/** A feature held to the untouched code (an extend project's): what must still hold, and the
 * baseline it is measured against. */
function FeatureDetails({ info }: { info: Record<string, unknown> }) {
  const constraints = strings(info.constraints);
  return (
    <div className="space-y-1 rounded-md border border-border p-2 text-xs">
      {constraints.length > 0 ? (
        <div>
          <p className="font-medium">Must still hold:</p>
          <ul className="list-disc pl-5">
            {constraints.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <BaselineSummary baseline={isRecord(info.baseline) ? info.baseline : null} />
    </div>
  );
}

function BaselineSummary({ baseline }: { baseline: Record<string, unknown> | null }) {
  const gates = baseline && isRecord(baseline.gates) ? baseline.gates : {};
  const named = (status: string[]) =>
    Object.entries(gates)
      .filter(([gate, s]) => gate !== "regression_tests" && status.includes(String(s)))
      .map(([gate]) => humanize(gate).toLowerCase());
  const passes = named(["pass", "warn"]);
  const fails = named(["fail"]);
  const tests = baseline && isRecord(baseline.tests) ? baseline.tests : null;
  const total = tests ? Number(tests.total ?? 0) : 0;
  const passed = tests ? Number(tests.passed ?? 0) : 0;
  const known = tests ? strings(tests.known).length : 0;
  const commit = baseline ? (str(baseline.commit_sha) ?? "").slice(0, 7) : "";
  if (!baseline) return null;
  return (
    <>
      <p>
        Measured on the untouched code{commit ? ` (commit ${commit})` : ""}:{" "}
        {passes.length > 0 ? `it passes ${joined(passes)}` : "no gate passed"}
        {fails.length > 0 ? `; it fails ${joined(fails)}` : ""}.{" "}
        {total === 0
          ? "It has no tests, so the regression check can only show that new tests pass."
          : `${String(total)} test${total === 1 ? "" : "s"}, ${String(passed)} passing${known > 0 ? `; ${String(known)} already failing (known failures)` : ""}.`}
      </p>
      <p className="text-muted-foreground">
        The changed code must pass what the untouched code passed, and every test that passed must
        still pass.
      </p>
    </>
  );
}

const RISK_TONE: Record<string, string> = {
  low: "text-success",
  medium: "text-warning",
  high: "text-destructive",
};

function plural(n: number, word: string): string {
  return `${String(n)} ${word}${n === 1 ? "" : "s"}`;
}

function FileList({ label, paths, total }: { label: string; paths: string[]; total: number }) {
  if (paths.length === 0) return null;
  return (
    <div>
      <p className="font-medium">{label}</p>
      <ul className="max-h-32 overflow-y-auto font-mono text-[11px]">
        {paths.map((p) => (
          <li key={p}>{p}</li>
        ))}
      </ul>
      {total > paths.length ? (
        <p className="text-muted-foreground">and {String(total - paths.length)} more</p>
      ) : null}
    </div>
  );
}

/** What the plan reaches in the existing code (15 §17), from the code index, before approval. */
function ImpactDetails({ impact }: { impact: Record<string, unknown> }) {
  if (impact.available !== true) {
    return (
      <p className="text-xs text-muted-foreground">
        No impact to show: {str(impact.reason) ?? "the code is not indexed"}.
      </p>
    );
  }
  const existing = strings(impact.existing);
  const places = strings(impact.new_places);
  const dependents = strings(impact.dependents);
  const tests = strings(impact.tests);
  const existingTotal = Number(impact.existing_total ?? existing.length);
  const dependentsTotal = Number(impact.dependents_total ?? dependents.length);
  const testsTotal = Number(impact.tests_total ?? tests.length);
  const risk = isRecord(impact.risk) ? impact.risk : {};
  const level = str(risk.level) ?? "low";
  const factors = strings(risk.factors);
  const commit = (str(impact.index_commit) ?? "").slice(0, 7);
  return (
    <div className="space-y-1 rounded-md border border-border p-2 text-xs">
      <p>
        <span className="font-medium">Impact:</span> changes{" "}
        {plural(existingTotal, "existing file")}
        {places.length > 0 ? `, adds files in ${plural(places.length, "place")}` : ""};{" "}
        {plural(dependentsTotal, "other file")} {dependentsTotal === 1 ? "imports" : "import"} them;{" "}
        {plural(testsTotal, "test file")} {testsTotal === 1 ? "covers" : "cover"} them.
      </p>
      <p>
        <span className="font-medium">Risk:</span>{" "}
        <span className={cn("font-medium", RISK_TONE[level])}>{level}</span>
        {factors.length > 0 ? ` (${factors.join("; ")})` : ""}.
      </p>
      <details>
        <summary className="cursor-pointer text-muted-foreground">
          Files, from the code index{commit ? ` at commit ${commit}` : ""}
          {impact.index_ready === false ? " (still being built: there may be more)" : ""}
        </summary>
        <div className="mt-1 grid grid-cols-1 gap-2 sm:grid-cols-2">
          <FileList label="Existing files it may change" paths={existing} total={existingTotal} />
          <FileList label="Where it adds files" paths={places} total={places.length} />
          <FileList label="Files that import them" paths={dependents} total={dependentsTotal} />
          <FileList label="Tests that cover them" paths={tests} total={testsTotal} />
        </div>
      </details>
    </div>
  );
}

function BudgetDetails({ details }: { details: Record<string, unknown> }) {
  const tasks = isRecord(details.tasks) ? details.tasks : {};
  const rows: [string, string][] = [
    [
      "Budget",
      `${humanize(str(details.scope) ?? "project")} limit ${formatUsd(str(details.limit_usd))}`,
    ],
    ["Spent", formatUsd(str(details.spent_usd))],
    ["This run", formatUsd(str(details.run_spent_usd))],
    ["Tasks", `${num(tasks.completed, "0")} done, ${num(tasks.remaining, "0")} remaining`],
    [
      "Estimated total",
      str(details.estimate_to_completion_usd)
        ? formatUsd(str(details.estimate_to_completion_usd))
        : "Not enough data yet",
    ],
  ];
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
      {rows.map(([label, value]) => (
        <div key={label} className="contents">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="tabular">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

const REVIEW_LISTED = 8;

function ReviewList({ label, items }: { label: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <div>
      <p className="font-medium">{label}</p>
      <ul className="list-disc pl-5 break-words">
        {items.slice(0, REVIEW_LISTED).map((item, i) => (
          <li key={`${String(i)}-${item}`}>{item}</li>
        ))}
      </ul>
      {items.length > REVIEW_LISTED ? (
        <p className="text-muted-foreground">and {String(items.length - REVIEW_LISTED)} more</p>
      ) : null}
    </div>
  );
}

/**
 * The review of the plan made before the approval was asked for: what has no test, what has no
 * gate, how long the longest chain is, and the ways each feature can fail. Nothing when the plan
 * carries no review.
 */
function PlanReviewDetails({ review }: { review: PlanReview | null }) {
  const line = review ? planReviewLine(review) : null;
  if (!review || !line) return null;
  const unhandled = review.failureModes.filter((m) => m.handled === false);
  const others = review.failureModes.filter((m) => m.handled !== false);
  return (
    <div
      role="group"
      aria-label="Plan review"
      className="space-y-1 rounded-md border border-border p-2 text-xs"
    >
      <p>
        <span className="font-medium">Plan review:</span>{" "}
        <span className={line.clean ? undefined : "text-warning"}>{line.text}</span>
      </p>
      <ReviewList label="Features without a test" items={review.featuresWithoutTests ?? []} />
      <ReviewList label="Tasks without a gate" items={review.tasksWithoutGates ?? []} />
      <ReviewList
        label="Failure modes the plan does not handle"
        items={unhandled.map((m) => (m.feature ? `${m.feature}: ${m.mode}` : m.mode))}
      />
      {others.length > 0 ? (
        <details>
          <summary className="cursor-pointer text-muted-foreground">
            {plural(others.length, "other failure mode")}
          </summary>
          <ul className="mt-1 list-disc pl-5 break-words">
            {others.slice(0, 20).map((m, i) => (
              <li key={`${String(i)}-${m.feature}-${m.mode}`}>
                {m.feature ? `${m.feature}: ` : ""}
                {m.mode}
                {m.handled === true ? " (handled)" : ""}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

/** The first list of records found under one of `keys` (the payload's name for it may vary). */
function firstRecords(details: Record<string, unknown>, keys: string[]): Record<string, unknown>[] {
  for (const key of keys) {
    const found = records(details[key]);
    if (found.length > 0) return found;
  }
  return [];
}

function firstStr(details: Record<string, unknown>, keys: string[]): string | null {
  for (const key of keys) {
    const found = str(details[key]);
    if (found !== null) return found;
  }
  return null;
}

const DB_FILE_KEYS = ["migration_file", "migration", "file", "path"];
const DB_LIST_KEYS = ["changes", "operations", "drops", "statements"];
const CHANGES_LISTED = 20;

/**
 * A migration that removes data: the file, and each table or column it drops or rewrites. Every
 * field is optional; whatever else the request carries is listed below as given.
 */
function DestructiveDbDetails({ details }: { details: Record<string, unknown> }) {
  const file = firstStr(details, DB_FILE_KEYS);
  const changes = firstRecords(details, DB_LIST_KEYS);
  return (
    <div className="space-y-2">
      <p className="rounded-md border border-destructive/40 bg-destructive/5 p-2 text-xs">
        Approving lets this migration run. The platform cannot bring back the data in what it
        removes.
      </p>
      {file ? (
        <p>
          <span className="text-muted-foreground">Migration</span>{" "}
          <code className="font-mono text-xs break-all">{file}</code>
        </p>
      ) : null}
      {changes.length > 0 ? (
        <ul
          aria-label="Destructive changes"
          className="space-y-1 rounded-md border border-border p-2"
        >
          {changes.slice(0, CHANGES_LISTED).map((change, i) => {
            const table = str(change.table);
            const column = str(change.column);
            const operation = str(change.operation);
            return (
              <li key={i} className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <span className="text-xs font-medium text-destructive uppercase">
                  {operation ? humanize(operation) : "Change"}
                </span>
                <code className="font-mono text-xs break-all">
                  {table ?? "unnamed table"}
                  {column ? `.${column}` : ""}
                </code>
              </li>
            );
          })}
          {changes.length > CHANGES_LISTED ? (
            <li className="text-xs text-muted-foreground">
              and {String(changes.length - CHANGES_LISTED)} more
            </li>
          ) : null}
        </ul>
      ) : (
        <p className="text-muted-foreground">
          The request does not list what the migration removes.
        </p>
      )}
      <GenericDetails details={details} omit={DB_FILE_KEYS} />
    </div>
  );
}

const UPGRADE_LIST_KEYS = ["upgrades", "dependencies", "packages", "changes"];

/** Dependencies moving to a new major version: each with where it is and where it goes. */
function DependencyUpgradeDetails({ details }: { details: Record<string, unknown> }) {
  const upgrades = firstRecords(details, UPGRADE_LIST_KEYS);
  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        A major version may change or remove what the code uses. Approving lets the run make the
        upgrade.
      </p>
      {upgrades.length > 0 ? (
        <ul aria-label="Major upgrades" className="space-y-1 rounded-md border border-border p-2">
          {upgrades.slice(0, CHANGES_LISTED).map((upgrade, i) => {
            const from = versionText(upgrade.from);
            const to = versionText(upgrade.to);
            const ecosystem = str(upgrade.ecosystem);
            return (
              <li key={i} className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <code className="font-mono text-xs break-all">
                  {str(upgrade.name) ?? "unnamed package"}
                </code>
                <span className="tabular text-xs">
                  {from ?? "?"} → {to ?? "?"}
                </span>
                {ecosystem ? (
                  <span className="text-xs text-muted-foreground">{ecosystem}</span>
                ) : null}
              </li>
            );
          })}
          {upgrades.length > CHANGES_LISTED ? (
            <li className="text-xs text-muted-foreground">
              and {String(upgrades.length - CHANGES_LISTED)} more
            </li>
          ) : null}
        </ul>
      ) : (
        <p className="text-muted-foreground">The request does not list the packages.</p>
      )}
      <GenericDetails details={details} />
    </div>
  );
}

/** A version as written in a manifest: a string, or a bare major number. */
function versionText(value: unknown): string | null {
  return typeof value === "number" && Number.isFinite(value) ? String(value) : str(value);
}

function GenericDetails({
  details,
  omit = [],
}: {
  details: Record<string, unknown>;
  omit?: string[];
}) {
  const entries = Object.entries(details).filter(
    ([k, v]) => v !== null && typeof v !== "object" && !omit.includes(k),
  );
  if (entries.length === 0) return null;
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
      {entries.slice(0, 8).map(([key, value]) => (
        <div key={key} className="contents">
          <dt className="text-muted-foreground">{humanize(key)}</dt>
          <dd className="break-words">{String(value as string | number | boolean)}</dd>
        </div>
      ))}
    </dl>
  );
}
