import { Check, Loader2, Play, Send, Undo2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { projectUrl } from "@/app/shell/current-project";
import { ProblemAlert, StatusBadge, type Tone } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, Field, Select } from "@/components/ui/field";
import {
  DEFAULT_TARGET,
  type UiChoice,
  useMigrationTargets,
  useStartMigration,
  useUiLayouts,
} from "@/features/analysis/queries";
import {
  type DossierExecution,
  useDossierApproval,
  useDossierExecution,
  useStartStep,
  useSubmitDossier,
  useWithdrawDossier,
} from "@/features/transformation/queries";

const RUN_TONE: Record<string, Tone> = {
  completed: "ok",
  failed: "fail",
  cancelled: "fail",
  running: "busy",
  queued: "busy",
  waiting_approval: "warn",
  paused: "warn",
  budget_exhausted: "warn",
};

function runLabel(run: { run_no: number; status: string }): string {
  return `Run #${String(run.run_no)}: ${run.status.replaceAll("_", " ")}`;
}

/**
 * The approval of a dossier version and what it starts (docs 18 §4.9). Before the approval:
 * what still stands in the way, and Submit. While it waits: who decides it, and Withdraw. After
 * it: the migration, then one feature run per step of approved requirements, in order. Nothing
 * is migrated or built from a dossier nobody approved.
 */
export function ApprovalPanel({
  projectId,
  version,
  status,
}: {
  projectId: string;
  version: number;
  /** The dossier's status: `in_review`, `approved`, `superseded`… */
  status: string;
}) {
  const approval = useDossierApproval(projectId, version);
  const submit = useSubmitDossier(projectId, version);
  const withdraw = useWithdrawDossier(projectId, version);
  const state = approval.data;

  if (status === "superseded") return null;
  if (approval.isError) return <ProblemAlert error={approval.error} />;
  if (!state) return null;
  const waiting = state.approval_status === "pending";
  const turnedDown = state.approval_status === "rejected" || state.approval_status === "expired";

  return (
    <Card className="space-y-3" role="region" aria-label="Approval">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-lg font-semibold">Approval</h2>
        {status === "approved" ? (
          <StatusBadge tone="ok" label="Approved" />
        ) : waiting ? (
          <StatusBadge tone="warn" label="Waiting for approval" />
        ) : turnedDown ? (
          <StatusBadge tone="fail" label={`Approval ${state.approval_status ?? ""}`} />
        ) : null}
      </div>

      {status === "approved" ? (
        <Execution projectId={projectId} version={version} />
      ) : waiting ? (
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <p className="min-w-0 flex-1">
            A project maintainer decides this version in the{" "}
            <Link
              className="font-medium text-accent hover:underline"
              to={projectUrl(projectId, "office")}
            >
              office inbox
            </Link>
            . It cannot be changed while it waits.
          </p>
          <Button
            size="sm"
            variant="outline"
            disabled={withdraw.isPending}
            onClick={() => {
              withdraw.mutate();
            }}
          >
            <Undo2 aria-hidden="true" className="size-4" /> Withdraw to change it
          </Button>
        </div>
      ) : (
        <>
          <p className="text-sm text-muted-foreground">
            Nothing is migrated or built until this version is approved. The approval covers the
            strategy, every item you approved, the requirements document and the screen changes that
            stand.
          </p>
          {state.blockers.length > 0 ? (
            <div className="text-sm">
              <p className="font-medium">Before it can be submitted:</p>
              <ul className="list-disc space-y-1 pl-5">
                {state.blockers.map((blocker) => (
                  <li key={blocker}>{blocker}</li>
                ))}
              </ul>
            </div>
          ) : (
            <Covered
              strategy={state.strategy_name}
              steps={state.steps}
              differences={state.known_differences}
            />
          )}
          <Button
            disabled={!state.can_submit || submit.isPending}
            onClick={() => {
              submit.mutate();
            }}
          >
            {submit.isPending ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <Send aria-hidden="true" className="size-4" />
            )}
            Submit version {version} for approval
          </Button>
        </>
      )}
      {submit.isError ? <ProblemAlert error={submit.error} /> : null}
      {withdraw.isError ? <ProblemAlert error={withdraw.error} /> : null}
    </Card>
  );
}

function Covered({
  strategy,
  steps,
  differences,
}: {
  strategy: string | null | undefined;
  steps: { step: number; name: string; requirements: string[] }[];
  differences: { item: string; title: string; endpoints: string[] }[];
}) {
  return (
    <dl className="space-y-2 text-sm">
      <div>
        <dt className="font-medium">Strategy</dt>
        <dd>{strategy ?? "Direct migration"}</dd>
      </div>
      <div>
        <dt className="font-medium">After the migration</dt>
        <dd>
          {steps.length === 0 ? (
            "Nothing: the migration preserves the application as it is."
          ) : (
            <ol className="list-decimal pl-5">
              {steps.map((step) => (
                <li key={step.step}>
                  {step.name}: {step.requirements.join(", ")}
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
            "None: every recorded answer must be the same after the migration."
          ) : (
            <ul className="list-disc pl-5">
              {differences.map((d) => (
                <li key={d.item}>
                  {d.item} {d.title}: {d.endpoints.join(", ")}
                </li>
              ))}
            </ul>
          )}
        </dd>
      </div>
    </dl>
  );
}

function Execution({ projectId, version }: { projectId: string; version: number }) {
  const execution = useDossierExecution(projectId, version);
  const plan = execution.data;
  if (execution.isError) return <ProblemAlert error={execution.error} />;
  if (!plan) return null;
  return (
    <ol className="space-y-3 text-sm">
      <li className="rounded-lg border border-border p-3">
        <MigrationStep projectId={projectId} plan={plan} />
      </li>
      {plan.steps.map((step) => (
        <li key={step.step} className="rounded-lg border border-border p-3">
          <StepRow projectId={projectId} version={version} step={step} />
        </li>
      ))}
    </ol>
  );
}

function MigrationStep({ projectId, plan }: { projectId: string; plan: DossierExecution }) {
  const migrate = useStartMigration(projectId);
  const targets = useMigrationTargets();
  const layouts = useUiLayouts();
  const modernize = plan.migration.ui_mode === "modernize";
  const [layout, setLayout] = useState("sidebar");
  const ui: UiChoice = modernize ? { mode: "modernize", layout } : { mode: "same" };
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">Migration</span>
        <span className="text-muted-foreground">
          {plan.migration.strategy === "incremental"
            ? "module by module behind a routing layer, each checked before the next starts"
            : modernize
              ? "everything the application does, in a redesigned UI"
              : "everything the application does and how it looks, on the new stack"}
        </span>
        {plan.migration_run ? (
          <StatusBadge
            tone={RUN_TONE[plan.migration_run.status] ?? "idle"}
            label={runLabel(plan.migration_run)}
          />
        ) : null}
      </div>
      {plan.can_migrate ? (
        <div className="flex flex-wrap items-end gap-3">
          {modernize ? (
            <div className="w-56">
              <Field label="Layout of the redesigned UI">
                {(props) => (
                  <Select
                    {...props}
                    value={layout}
                    onChange={(e) => {
                      setLayout(e.target.value);
                    }}
                  >
                    {(layouts.query.data?.items ?? [{ id: "sidebar", name: "Sidebar" }]).map(
                      (option) => (
                        <option key={option.id} value={option.id}>
                          {option.name}
                        </option>
                      ),
                    )}
                  </Select>
                )}
              </Field>
            </div>
          ) : null}
          <Button
            size="sm"
            disabled={migrate.mutation.isPending}
            onClick={() => {
              migrate.mutation.mutate({
                ui,
                target: targets.query.data?.items[0] ?? DEFAULT_TARGET,
                dossierVersion: plan.version,
              });
            }}
          >
            {migrate.mutation.isPending ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <Play aria-hidden="true" className="size-4" />
            )}
            Start the migration
          </Button>
        </div>
      ) : plan.reason ? (
        <p className="text-muted-foreground">{plan.reason}</p>
      ) : null}
      {migrate.mutation.isError ? <ProblemAlert error={migrate.mutation.error} /> : null}
    </div>
  );
}

function StepRow({
  projectId,
  version,
  step,
}: {
  projectId: string;
  version: number;
  step: DossierExecution["steps"][number];
}) {
  const start = useStartStep(projectId, version);
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">
          Step {step.step}: {step.name}
        </span>
        {step.run ? (
          <StatusBadge tone={RUN_TONE[step.run.status] ?? "idle"} label={runLabel(step.run)} />
        ) : null}
      </div>
      <p className="font-mono text-xs text-muted-foreground">{step.requirements.join(", ")}</p>
      {step.can_start ? (
        <Button
          size="sm"
          variant="outline"
          disabled={start.isPending}
          onClick={() => {
            start.mutate(step.step);
          }}
        >
          {start.isPending ? (
            <Loader2 aria-hidden="true" className="size-4 animate-spin" />
          ) : (
            <Check aria-hidden="true" className="size-4" />
          )}
          Build step {step.step}
        </Button>
      ) : step.reason ? (
        <p className="text-muted-foreground">{step.reason}</p>
      ) : null}
      {start.isError ? <ProblemAlert error={start.error} /> : null}
    </div>
  );
}
