import { BadgeCheck, Download, FileArchive, ShieldAlert } from "lucide-react";
import { useMemo } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { isRecord } from "@/api/client";
import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { NotYet, ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { buttonVariants } from "@/components/ui/button-variants";
import { Markdown } from "@/features/architecture/Markdown";
import { useArchitecture } from "@/features/architecture/queries";
import {
  type GateRow,
  gateFailed,
  gatePassed,
  readiness,
  type ReadinessScore,
} from "@/features/delivery/readiness";
import { GeneratedDocs } from "@/features/delivery/GeneratedDocs";
import { ReleaseReport } from "@/features/delivery/ReleaseReport";
import { PhaseDemoSection } from "@/features/delivery/PhaseDemo";
import { ScorecardSection } from "@/features/delivery/ReadinessScorecard";
import { useScorecard } from "@/features/delivery/scorecard";
import { humanize } from "@/features/execution/roles";
import { useExecution } from "@/features/execution/store";
import { FILE_OPS, rawFileUrl, useFileContent } from "@/features/files/queries";
import { useServed } from "@/features/files/served";
import { canEditProject } from "@/features/preview/queries";
import { useProject } from "@/features/projects/queries";
import { projectStatusTone, runStatusTone } from "@/features/projects/project-status";
import { implStatusTone } from "@/features/requirements/labels";
import { traceabilityCsvUrl, useSpec, useTraceability } from "@/features/requirements/queries";
import { useGates } from "@/features/testing/queries";
import {
  exportDownloadUrl,
  isExportPending,
  useCreateExport,
  useExports,
} from "@/features/versions/queries";
import { isBlocked, isHardBlocked } from "@/features/versions/types";
import { formatDateTime, formatDuration, secondsBetween } from "@/lib/format";
import { cn } from "@/lib/utils";

/** `/projects/:projectId/delivery`: what was built and whether it is ready (02 §8.8, FR-DEL-07). */
export function DeliveryPage() {
  const { projectId = "" } = useParams();
  const project = useProject(projectId);
  const run = useExecution((s) => s.run);
  const tasks = useExecution((s) => s.tasks);
  const liveGates = useExecution((s) => s.gates);
  const gatesApi = useGates(projectId);
  const trace = useTraceability(projectId);
  const spec = useSpec(projectId);

  // Gate results from the API when it serves them, else the run's gate.* events.
  const gates = useMemo<GateRow[]>(() => {
    const items = gatesApi.query.data?.items;
    if (items) {
      return items.map((g) => ({
        gateType: g.gate_type,
        status: g.status,
        blocking: g.blocking,
        blockers: g.blockers_count,
      }));
    }
    return Object.values(liveGates).map((g) => ({
      gateType: g.gateType,
      status: g.status,
      blocking: g.blocking,
      blockers: g.blockers,
    }));
  }, [gatesApi.query.data, liveGates]);

  const failedTasks = Object.values(tasks).filter(
    (t) => t.status === "failed" || t.status === "blocked",
  ).length;
  // The same query the scorecard section shows (one request).
  const card = useScorecard(projectId).query.data;
  const score: ReadinessScore | null =
    card?.status === "ready" && card.overall != null
      ? {
          score: card.overall,
          target: card.target,
          loop: card.readiness
            ? {
                status: card.readiness.status,
                round: card.readiness.round,
                max_rounds: card.readiness.max_rounds,
              }
            : null,
        }
      : null;
  const rows = trace.query.data?.rows;
  // Only the kinds requirements coverage judges (aifp.requirements.coverage): a constraint is never
  // marked implemented, so it cannot count as missing. A requirement built by completed tasks that
  // no passing test verifies (`partial`) is its own reason, not "not implemented" (found on an
  // extend feature whose stories were all built).
  const must = rows?.filter((r) => r.priority === "must" && COVERED_KINDS.has(r.kind));
  const mustNotImplemented = must
    ? must.filter((r) => r.implStatus !== "implemented" && r.implStatus !== "partial").length
    : null;
  const mustUnverified = must ? must.filter((r) => r.implStatus === "partial").length : null;
  const openConflicts = spec.query.data ? spec.query.data.conflicts.length : null;

  if (project.isPending) return <Skeleton className="m-6 h-64" />;
  if (project.isError)
    return (
      <div className="p-6">
        <ProblemAlert error={project.error} onRetry={() => void project.refetch()} />
      </div>
    );
  const p = project.data;
  const verdict = readiness({
    projectStatus: p.status,
    run,
    gates,
    mustNotImplemented,
    mustUnverified,
    openConflicts,
    failedTasks,
    score,
  });
  const status = projectStatusTone(p.status);

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-4 md:p-6">
      <div className="mx-auto max-w-6xl space-y-6">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <h1 className="text-2xl font-semibold md:text-[1.75rem]">Delivery</h1>
            <p className="text-sm text-muted-foreground">
              {p.name}, {humanize(p.mode).toLowerCase()} project. Everything here comes from the
              run, its gates and the requirements.
            </p>
            <StatusBadge tone={status.tone} label={status.label} />
          </div>
          <Verdict ready={verdict.ready} reasons={verdict.reasons} />
        </header>

        <ScorecardSection projectId={projectId} canEdit={canEditProject(p.my_role)} />

        <PhaseDemoSection projectId={projectId} canEdit={canEditProject(p.my_role)} />

        <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
          <div className="space-y-5">
            <Section title="Summary">
              {p.description ? (
                <p className="whitespace-pre-wrap">{p.description}</p>
              ) : (
                <p className="text-muted-foreground">No description.</p>
              )}
              {run ? (
                <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  <Fact
                    label="Run"
                    value={`#${String(run.run_no)} ${humanize(run.kind).toLowerCase()}`}
                  />
                  <Fact label="Status" value={runStatusTone(run.status).label} />
                  <Fact
                    label="Duration"
                    value={formatDuration(secondsBetween(run.started_at, run.completed_at))}
                  />
                  <Fact
                    label="Finished"
                    value={run.completed_at ? formatDateTime(run.completed_at) : "–"}
                  />
                </dl>
              ) : (
                <p className="text-muted-foreground">No run yet.</p>
              )}
            </Section>
            <Features projectId={projectId} trace={trace} />
            <Limitations
              mustNotImplemented={mustNotImplemented}
              mustUnverified={mustUnverified}
              openConflicts={openConflicts}
              failedTasks={failedTasks}
              gates={gates}
              projectId={projectId}
            />
            <Deployment projectId={projectId} />
            <ReleaseReport projectId={projectId} />
            <GeneratedDocs projectId={projectId} />
          </div>
          <div className="space-y-5">
            <Stack stack={p.tech_stack} />
            <ArchitectureOverview projectId={projectId} />
            <Gates
              gates={gates}
              source={gatesApi.query.data ? "api" : "events"}
              missing={gatesApi.available === "missing"}
            />
            <Downloads projectId={projectId} />
          </div>
        </div>
      </div>
    </div>
  );
}

function Verdict({ ready, reasons }: { ready: boolean; reasons: string[] }) {
  return (
    <section
      aria-label={ready ? "Production-ready" : "Not production-ready"}
      className={cn(
        "max-w-md rounded-xl border p-4 text-sm",
        ready
          ? "border-success-fill/60 bg-success-fill/10"
          : "border-warning-fill/60 bg-warning-fill/10",
      )}
    >
      <p className="flex items-center gap-2 text-base font-semibold">
        {ready ? (
          <BadgeCheck aria-hidden="true" className="size-5 text-success" />
        ) : (
          <ShieldAlert aria-hidden="true" className="size-5 text-warning" />
        )}
        {ready ? "Production-ready" : "Not production-ready"}
      </p>
      {ready ? (
        <p className="mt-1 text-muted-foreground">
          The run completed and every blocking gate passed.
        </p>
      ) : (
        <ul className="mt-2 list-disc space-y-0.5 pl-5">
          {reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Section({
  title,
  children,
  action,
}: {
  title: string;
  children: React.ReactNode;
  action?: React.ReactNode;
}) {
  return (
    <section
      aria-label={title}
      className="space-y-3 rounded-xl border border-border bg-card p-5 text-sm"
    >
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-base font-semibold">{title}</h2>
        {action}
      </div>
      {children}
    </section>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="font-medium">{value}</dd>
    </div>
  );
}

const FEATURE_KINDS = new Set(["functional", "user_story"]);
const COVERED_KINDS = new Set(["functional", "acceptance_criterion"]);

function Features({
  projectId,
  trace,
}: {
  projectId: string;
  trace: ReturnType<typeof useTraceability>;
}) {
  const link = (
    <Link to={projectUrl(projectId, "requirements")} className="text-accent hover:underline">
      All requirements
    </Link>
  );
  if (trace.available === "missing") {
    return (
      <Section title="Implemented features">
        <WaitingOnBackend
          compact
          operation="GET /api/v1/projects/{project_id}/traceability"
          feature="Implemented features"
          phase="P4"
        />
      </Section>
    );
  }
  if (trace.query.isPending)
    return (
      <Section title="Implemented features">
        <Skeleton className="h-24" />
      </Section>
    );
  if (trace.query.isError) {
    return (
      <Section title="Implemented features">
        <ProblemAlert error={trace.query.error} onRetry={() => void trace.query.refetch()} />
      </Section>
    );
  }
  const features = trace.query.data.rows.filter((r) => FEATURE_KINDS.has(r.kind));
  const done = features.filter((r) => r.implStatus === "implemented").length;
  return (
    <Section title="Implemented features" action={link}>
      {features.length === 0 ? (
        <p className="text-muted-foreground">No functional requirements recorded yet.</p>
      ) : (
        <>
          <p className="tabular text-muted-foreground">
            {done} of {features.length} implemented, verified by gate evidence.
          </p>
          <ul className="divide-y divide-border rounded-md border border-border">
            {features.slice(0, 12).map((r) => {
              const tone = implStatusTone(r.implStatus);
              return (
                <li key={r.id} className="flex items-center gap-3 px-3 py-2">
                  <code className="shrink-0 font-mono text-xs text-muted-foreground">
                    {r.reqKey}
                  </code>
                  <span className="min-w-0 flex-1 truncate" title={r.title}>
                    {r.title}
                  </span>
                  <StatusBadge tone={tone.tone} label={tone.label} />
                </li>
              );
            })}
          </ul>
          {features.length > 12 ? (
            <p className="text-xs text-muted-foreground">And {features.length - 12} more.</p>
          ) : null}
        </>
      )}
    </Section>
  );
}

function Limitations({
  mustNotImplemented,
  mustUnverified,
  openConflicts,
  failedTasks,
  gates,
  projectId,
}: {
  mustNotImplemented: number | null;
  mustUnverified: number | null;
  openConflicts: number | null;
  failedTasks: number;
  gates: GateRow[];
  projectId: string;
}) {
  const items: { text: string; to: string }[] = [];
  const count = (n: number, one: string, many: string) => `${String(n)} ${n === 1 ? one : many}`;
  if (mustNotImplemented) {
    items.push({
      text: count(
        mustNotImplemented,
        "must-have requirement is not implemented.",
        "must-have requirements are not implemented.",
      ),
      to: projectUrl(projectId, "requirements"),
    });
  }
  if (mustUnverified) {
    items.push({
      text: count(
        mustUnverified,
        "must-have requirement is built but not verified by a test.",
        "must-have requirements are built but not verified by a test.",
      ),
      to: projectUrl(projectId, "requirements"),
    });
  }
  if (openConflicts) {
    items.push({
      text: count(
        openConflicts,
        "requirement conflict is unresolved.",
        "requirement conflicts are unresolved.",
      ),
      to: projectUrl(projectId, "requirements"),
    });
  }
  if (failedTasks) {
    items.push({
      text: count(failedTasks, "task failed or is blocked.", "tasks failed or are blocked."),
      to: projectUrl(projectId, "tasks"),
    });
  }
  for (const g of gates.filter((x) => gateFailed(x.status) && x.blocking === false)) {
    items.push({
      text: `The ${humanize(g.gateType).toLowerCase()} gate failed (not blocking).`,
      to: projectUrl(projectId, "tests"),
    });
  }
  return (
    <Section title="Remaining limitations">
      {items.length === 0 ? (
        <p className="text-muted-foreground">
          None recorded by the run, its gates or the requirements.
        </p>
      ) : (
        <ul className="list-disc space-y-1 pl-5">
          {items.map((i) => (
            <li key={i.text}>
              <Link to={i.to} className="hover:underline">
                {i.text}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

function Deployment({ projectId }: { projectId: string }) {
  const served = useServed(FILE_OPS.content);
  const readme = useFileContent(projectId, "head", "README.md", served);
  const navigate = useNavigate();
  return (
    <Section title="Deployment instructions">
      {served === "missing" ? (
        <WaitingOnBackend
          compact
          operation={FILE_OPS.content}
          feature="The generated README"
          phase="P3"
        />
      ) : readme.isPending ? (
        <Skeleton className="h-24" />
      ) : readme.isError || !readme.data.content ? (
        <p className="text-muted-foreground">The Technical Writer has not produced a README yet.</p>
      ) : (
        <div className="max-h-96 overflow-y-auto">
          <Markdown
            source={readme.data.content}
            docPath="README.md"
            onOpenFile={(path) => {
              void navigate(`${projectUrl(projectId, "files")}?open=${encodeURIComponent(path)}`);
            }}
            fileHref={(path) =>
              `${projectUrl(projectId, "files")}?open=${encodeURIComponent(path)}`
            }
            imageUrl={(path) => rawFileUrl(projectId, path, "head")}
            idPrefix="readme-"
          />
        </div>
      )}
    </Section>
  );
}

function stackRows(stack: Record<string, unknown>): [string, string][] {
  const rows: [string, string][] = [];
  for (const [part, value] of Object.entries(stack)) {
    if (isRecord(value)) {
      const text = Object.values(value)
        .filter((v): v is string => typeof v === "string")
        .map(humanize)
        .join(", ");
      if (text) rows.push([humanize(part), text]);
    } else if (Array.isArray(value)) {
      const text = value
        .filter((v): v is string => typeof v === "string")
        .map(humanize)
        .join(", ");
      if (text) rows.push([humanize(part), text]);
    }
  }
  return rows;
}

function Stack({ stack }: { stack: Record<string, unknown> }) {
  const rows = stackRows(stack);
  return (
    <Section title="Technology stack">
      {rows.length === 0 ? (
        <p className="text-muted-foreground">
          {stack.recommended === true
            ? "Chosen by the Researcher during planning."
            : "Not specified."}
        </p>
      ) : (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5">
          {rows.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-muted-foreground">{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      )}
    </Section>
  );
}

function ArchitectureOverview({ projectId }: { projectId: string }) {
  const arch = useArchitecture(projectId);
  return (
    <Section
      title="Architecture overview"
      action={
        <Link to={projectUrl(projectId, "architecture")} className="text-accent hover:underline">
          Full document
        </Link>
      }
    >
      {arch.served === "missing" ? (
        <WaitingOnBackend
          compact
          operation="GET /api/v1/projects/{project_id}/architecture"
          feature="The architecture"
          phase="P4"
        />
      ) : arch.query.isPending ? (
        <Skeleton className="h-16" />
      ) : arch.query.isError ? (
        <p className="text-muted-foreground">No architecture yet.</p>
      ) : (
        <>
          <p>{arch.query.data.summary || "No summary."}</p>
          <p className="text-xs text-muted-foreground">
            Version {arch.query.data.version}, {humanize(arch.query.data.status).toLowerCase()},{" "}
            {arch.query.data.components.length} components, {arch.query.data.decisions.length}{" "}
            decisions.
          </p>
        </>
      )}
    </Section>
  );
}

function Gates({
  gates,
  source,
  missing,
}: {
  gates: GateRow[];
  source: "api" | "events";
  missing: boolean;
}) {
  return (
    <Section title="Build, test and security">
      {gates.length === 0 ? (
        <p className="text-muted-foreground">No gate has run yet.</p>
      ) : (
        <ul className="divide-y divide-border rounded-md border border-border">
          {gates.map((g) => (
            <li key={g.gateType} className="flex items-center justify-between gap-3 px-3 py-2">
              <span>
                {humanize(g.gateType)}
                {g.blocking === false ? (
                  <span className="text-xs text-muted-foreground"> (not blocking)</span>
                ) : null}
              </span>
              <StatusBadge
                tone={
                  gatePassed(g.status)
                    ? "ok"
                    : gateFailed(g.status)
                      ? "fail"
                      : g.status === "running"
                        ? "busy"
                        : "idle"
                }
                label={
                  gatePassed(g.status)
                    ? "Passed"
                    : gateFailed(g.status)
                      ? "Failed"
                      : humanize(g.status)
                }
              />
            </li>
          ))}
        </ul>
      )}
      {source === "events" ? (
        <p className="text-xs text-muted-foreground">
          {missing
            ? "From the run's gate events; evidence links arrive with GET /api/v1/projects/{project_id}/gates (P4)."
            : "From the run's gate events."}
        </p>
      ) : null}
    </Section>
  );
}

function Downloads({ projectId }: { projectId: string }) {
  const exports = useExports(projectId);
  const create = useCreateExport(projectId);
  const latest = exports.query.data?.find((j) => j.kind === "source_zip");
  return (
    <Section title="Downloads">
      <ul className="space-y-2">
        <li className="flex flex-wrap items-center justify-between gap-2">
          <span className="flex items-center gap-2">
            <FileArchive aria-hidden="true" className="size-4 text-muted-foreground" /> Source code
            (ZIP)
          </span>
          {exports.served === "missing" || create.served === "missing" ? (
            <span className="text-xs text-muted-foreground">Arrives in P4 (POST …/exports)</span>
          ) : latest && isBlocked(latest) ? (
            // The last ZIP was held back by the secret scan: say why, where to review it.
            <span className="flex flex-wrap items-center gap-2 text-xs">
              <span
                className={cn(
                  "flex items-center gap-1",
                  isHardBlocked(latest) ? "text-destructive" : "text-amber-800 dark:text-amber-300",
                )}
              >
                <ShieldAlert aria-hidden="true" className="size-3.5" />
                {isHardBlocked(latest)
                  ? "Blocked: credentials in the code"
                  : "Blocked: possible credentials to review"}
              </span>
              <Link
                to={projectUrl(projectId, "versions")}
                className={buttonVariants({ size: "sm", variant: "outline" })}
              >
                Review
              </Link>
            </span>
          ) : latest?.status === "succeeded" ? (
            <a
              href={exportDownloadUrl(projectId, latest.id)}
              className={buttonVariants({ size: "sm", variant: "outline" })}
            >
              <Download aria-hidden="true" className="size-4" /> Download ZIP
            </a>
          ) : latest && isExportPending(latest.status) ? (
            <StatusBadge tone="busy" label="Preparing" />
          ) : (
            <Button
              size="sm"
              variant="outline"
              disabled={create.mutation.isPending}
              onClick={() => {
                create.mutation.mutate(
                  {
                    includeContext: true,
                    includeReports: true,
                    includeTests: true,
                    includeDelivery: true,
                  },
                  {
                    onSuccess: () => {
                      toast.ok(
                        "Export started",
                        "The ZIP is checked for secrets before it can be downloaded.",
                      );
                    },
                    onError: (error) => {
                      toast.error("Could not start the export", error);
                    },
                  },
                );
              }}
            >
              Create ZIP
            </Button>
          )}
        </li>
        <li className="flex flex-wrap items-center justify-between gap-2">
          <span>Traceability matrix (CSV)</span>
          <a
            href={traceabilityCsvUrl(projectId)}
            aria-label="Download the traceability matrix (CSV)"
            className={buttonVariants({ size: "sm", variant: "outline" })}
          >
            <Download aria-hidden="true" className="size-4" /> Download
          </a>
        </li>
        <li>
          <NotYet phase="P9">
            Test reports, migration and change reports, Git export and project configuration
          </NotYet>
        </li>
      </ul>
    </Section>
  );
}
