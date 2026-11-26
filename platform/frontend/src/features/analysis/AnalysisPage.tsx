import {
  AlertTriangle,
  Boxes,
  CheckCircle2,
  CircleDashed,
  Clock,
  Database,
  Download,
  FileText,
  KeyRound,
  Loader2,
  Route,
  ScanSearch,
  ShieldCheck,
  Users,
  XCircle,
  type LucideIcon,
} from "lucide-react";
import { type ReactNode, useState } from "react";

import { isRecord } from "@/api/client";
import { Link, useParams } from "react-router";

import { projectUrl } from "@/app/shell/current-project";

import { WaitingOnBackend } from "@/components/EndpointGate";
import { AnalysisReports } from "@/features/analysis/Reports";
import { UiChoicePanel } from "@/features/analysis/UiChoice";
import { Markdown } from "@/features/architecture/Markdown";
import { EmptyState, ProblemAlert, Skeleton } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/field";
import { Tabs } from "@/components/ui/tabs";
import { tabId, tabPanelId } from "@/components/ui/tab-ids";
import {
  ANALYSIS_OPS,
  DEFAULT_TARGET,
  equivalenceOf,
  type GoldenCase,
  isActiveMigration,
  type MigrationJob,
  useGoldenCases,
  useMigrationReport,
  useMigrations,
  useMigrationTargets,
  useStartMigration,
  type AnalysisReportType,
  type AppModel,
  type Compatibility,
  type CompatibilityRow,
  type InstructionFile,
  type RouteListing,
  type Endpoint,
  type Entity,
  type SourceAnalysis,
  reportIds,
  useAnalyseSource,
  useSourceAnalysis,
} from "@/features/analysis/queries";
import { useDossiers } from "@/features/transformation/queries";
import { stackName, targetMismatch } from "@/features/analysis/target";
import { useProject } from "@/features/projects/queries";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

type View = "use_cases" | "endpoints" | "data" | "migration" | "gaps" | "reports";

const STACKS: Record<string, string> = { laravel: "Laravel", aspnetcore: "ASP.NET Core" };

const METHOD_TONE: Record<string, string> = {
  GET: "bg-sky-500/10 text-sky-700 dark:text-sky-300",
  POST: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  PUT: "bg-amber-500/10 text-amber-700 dark:text-amber-300",
  PATCH: "bg-amber-500/10 text-amber-700 dark:text-amber-300",
  DELETE: "bg-rose-500/10 text-rose-700 dark:text-rose-300",
};

function stackLabel(stack: string): string {
  const [name, version] = stack.split("@");
  const label = STACKS[name ?? ""] ?? name ?? stack;
  return version && version !== "unknown" ? `${label} ${version}` : label;
}

function Method({ method }: { method: string }) {
  return (
    <span
      className={cn(
        "inline-flex w-16 shrink-0 justify-center rounded-md px-1.5 py-0.5 font-mono text-xs font-semibold",
        METHOD_TONE[method] ?? "bg-muted text-muted-foreground",
      )}
    >
      {method}
    </span>
  );
}

function Chip({ children, tone = "muted" }: { children: ReactNode; tone?: "muted" | "accent" }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium",
        tone === "accent" ? "bg-accent/10 text-accent" : "bg-muted text-muted-foreground",
      )}
    >
      {children}
    </span>
  );
}

function Stat({ icon: Icon, label, value }: { icon: LucideIcon; label: string; value: number }) {
  return (
    <div className="flex items-center gap-3 rounded-lg border border-border bg-card p-4 shadow-sm">
      <span className="grid size-10 place-items-center rounded-full bg-accent/10 text-accent">
        <Icon aria-hidden="true" className="size-5" />
      </span>
      <div>
        <p className="tabular text-2xl font-semibold leading-none">{value}</p>
        <p className="mt-1 text-xs text-muted-foreground">{label}</p>
      </div>
    </div>
  );
}

/** Where a fact came from: the first source reference, the rest in the tooltip. */
function Source({ refs }: { refs: string[] }) {
  if (refs.length === 0) return null;
  return (
    <span className="truncate font-mono text-xs text-muted-foreground" title={refs.join("\n")}>
      {refs[0]}
    </span>
  );
}

function UseCases({ model }: { model: AppModel }) {
  const endpoints = new Map(model.endpoints.map((e) => [e.id, e]));
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      {model.modules.map((module) => (
        <Card key={module.id} className="space-y-3">
          <h3 className="flex items-center gap-2 font-semibold">
            <Boxes aria-hidden="true" className="size-4 text-accent" /> {module.name}
            <span className="text-xs font-normal text-muted-foreground">
              {module.use_cases.length} use {module.use_cases.length === 1 ? "case" : "cases"}
            </span>
          </h3>
          <ul className="space-y-2">
            {module.use_cases.map((useCase) => {
              const endpoint = endpoints.get(useCase.endpoint);
              return (
                <li key={useCase.id} className="rounded-md border border-border p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="font-medium">{useCase.statement}</p>
                    <Chip tone={useCase.actor === "anyone" ? "muted" : "accent"}>
                      <Users aria-hidden="true" className="size-3" /> {useCase.actor}
                    </Chip>
                  </div>
                  {endpoint ? (
                    <p className="mt-1.5 flex items-center gap-2 text-sm">
                      <Method method={endpoint.method} />
                      <span className="truncate font-mono text-xs">{endpoint.path}</span>
                    </p>
                  ) : null}
                  {useCase.authorization.length > 0 || useCase.validation ? (
                    <p className="mt-1.5 flex flex-wrap gap-1.5">
                      {useCase.authorization.map((policy) => (
                        <Chip key={policy}>
                          <ShieldCheck aria-hidden="true" className="size-3" /> {policy}
                        </Chip>
                      ))}
                      {useCase.validation ? <Chip>validates {useCase.validation}</Chip> : null}
                    </p>
                  ) : null}
                </li>
              );
            })}
          </ul>
        </Card>
      ))}
    </div>
  );
}

function Endpoints({ endpoints }: { endpoints: Endpoint[] }) {
  return (
    <Card className="overflow-x-auto p-0">
      <table className="w-full min-w-[44rem] text-sm">
        <thead className="border-b border-border text-left text-xs text-muted-foreground">
          <tr>
            <th className="px-4 py-2 font-medium">Endpoint</th>
            <th className="px-4 py-2 font-medium">Access</th>
            <th className="px-4 py-2 font-medium">Validation</th>
            <th className="px-4 py-2 font-medium">Source</th>
          </tr>
        </thead>
        <tbody>
          {endpoints.map((endpoint) => (
            <tr key={endpoint.id} className="border-b border-border last:border-0">
              <td className="px-4 py-2">
                <span className="flex items-center gap-2">
                  <Method method={endpoint.method} />
                  <span className="font-mono text-xs">{endpoint.path}</span>
                </span>
              </td>
              <td className="px-4 py-2 text-xs">
                {endpoint.auth.required ? (
                  <span className="inline-flex items-center gap-1">
                    <KeyRound aria-hidden="true" className="size-3" />
                    {[...(endpoint.roles ?? []), ...endpoint.authorization].join(", ") ||
                      "Signed in"}
                  </span>
                ) : (
                  <span className="text-muted-foreground">Public</span>
                )}
              </td>
              <td className="px-4 py-2 text-xs">{endpoint.request?.schema_ref ?? "–"}</td>
              <td className="max-w-56 px-4 py-2">
                <Source refs={endpoint.provenance.source_refs} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

function describe(field: Entity["fields"][number]): string {
  const parts = [field.type];
  if (field.max_length) parts[0] = `${field.type}(${String(field.max_length)})`;
  if (field.precision !== undefined)
    parts[0] = `${field.type}(${String(field.precision)},${String(field.scale ?? 0)})`;
  if (field.pk) parts.push("key");
  if (field.unique) parts.push("unique");
  if (field.nullable) parts.push("optional");
  if (field.semantic === "password_hash") parts.push("password hash");
  if (field.semantic === "soft_delete") parts.push("soft delete");
  const target = field.references?.table ?? field.references?.entity;
  if (target) parts.push(`→ ${target}`);
  return parts.join(" · ");
}

function Data({ model }: { model: AppModel }) {
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {model.entities.map((entity) => (
          <Card key={entity.id} className="space-y-3">
            <div className="flex items-baseline justify-between gap-2">
              <h3 className="flex items-center gap-2 font-semibold">
                <Database aria-hidden="true" className="size-4 text-accent" /> {entity.name}
              </h3>
              <span className="font-mono text-xs text-muted-foreground">{entity.table}</span>
            </div>
            <ul className="divide-y divide-border text-sm">
              {entity.fields.map((field) => (
                <li key={field.name} className="flex justify-between gap-3 py-1.5">
                  <span className="font-mono text-xs">{field.name}</span>
                  <span className="text-right text-xs text-muted-foreground">
                    {describe(field)}
                  </span>
                </li>
              ))}
            </ul>
            {entity.relations.length > 0 ? (
              <p className="flex flex-wrap gap-1.5">
                {entity.relations.map((relation) => (
                  <Chip key={relation.name}>
                    {relation.name}: {relation.kind.replaceAll("_", " ")}
                  </Chip>
                ))}
              </p>
            ) : null}
            <Source refs={entity.provenance.source_refs} />
          </Card>
        ))}
      </div>
      {model.framework_tables.length > 0 ? (
        <p className="text-sm text-muted-foreground">
          Framework tables (kept as they are):{" "}
          {model.framework_tables.map((t) => t.table).join(", ")}
        </p>
      ) : null}
    </div>
  );
}

const STATUS_ORDER: CompatibilityRow["mapping_status"][] = [
  "unsupported",
  "manual",
  "adapted",
  "direct",
];
const STATUS_TONE: Record<CompatibilityRow["mapping_status"], string> = {
  direct: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  adapted: "bg-sky-500/10 text-sky-700 dark:text-sky-300",
  manual: "bg-amber-500/10 text-amber-700 dark:text-amber-300",
  unsupported: "bg-rose-500/10 text-rose-700 dark:text-rose-300",
};
const STATUS_TEXT: Record<CompatibilityRow["mapping_status"], string> = {
  direct: "Direct",
  adapted: "Adapted",
  manual: "Needs a decision",
  unsupported: "Unsupported",
};

function pairLabel(pair: string): string {
  const [source] = pair.split("->");
  return `${STACKS[source ?? ""] ?? source ?? pair} → FastAPI + React`;
}

/** Stage 3 of a migration (15 §5.3): how each element of the application maps to the target,
 * with what needs a decision first. */
function Migration({ compatibility }: { compatibility: Compatibility | null | undefined }) {
  if (!compatibility) {
    return (
      <EmptyState title="No mapping for this stack yet">
        Mappings exist for Laravel, ASP.NET Core, Express, Flask and Spring Boot applications.
      </EmptyState>
    );
  }
  const { summary } = compatibility;
  const ordered = [...compatibility.rows].sort(
    (a, b) =>
      STATUS_ORDER.indexOf(a.mapping_status) - STATUS_ORDER.indexOf(b.mapping_status) ||
      a.kind.localeCompare(b.kind),
  );
  return (
    <div className="space-y-4">
      <Card className="space-y-2">
        <h3 className="font-semibold">{pairLabel(compatibility.pair)}</h3>
        <p className="flex flex-wrap gap-1.5">
          {STATUS_ORDER.map((status) => (
            <span
              key={status}
              className={cn("rounded-full px-2 py-0.5 text-xs font-medium", STATUS_TONE[status])}
            >
              {summary[status]} {STATUS_TEXT[status].toLowerCase()}
            </span>
          ))}
          {summary.high_risk > 0 ? <Chip>{summary.high_risk} high risk</Chip> : null}
        </p>
        <p className="text-sm text-muted-foreground">
          {summary.complete
            ? `Every one of the ${String(summary.elements)} elements has a mapping rule. Adapted elements carry a known difference that the migration tests and reports.`
            : `${String(summary.unclassified.length)} elements have no mapping rule yet: ${summary.unclassified.join(", ")}.`}
        </p>
      </Card>
      <Card className="overflow-x-auto p-0">
        <table className="w-full min-w-[48rem] text-sm">
          <thead className="border-b border-border text-left text-xs text-muted-foreground">
            <tr>
              <th className="px-4 py-2 font-medium">Element</th>
              <th className="px-4 py-2 font-medium">Mapping</th>
              <th className="px-4 py-2 font-medium">Becomes</th>
            </tr>
          </thead>
          <tbody>
            {ordered.map((row) => (
              <tr key={row.element_id} className="border-b border-border align-top last:border-0">
                <td className="px-4 py-2">
                  <span className="block font-mono text-xs">{row.name}</span>
                  <span className="text-xs text-muted-foreground">
                    {row.kind.replace("_", " ")}
                  </span>
                </td>
                <td className="px-4 py-2">
                  <span
                    className={cn(
                      "inline-flex rounded-full px-2 py-0.5 text-xs font-medium",
                      STATUS_TONE[row.mapping_status],
                    )}
                  >
                    {STATUS_TEXT[row.mapping_status]}
                  </span>
                  <span className="mt-1 block font-mono text-[11px] text-muted-foreground">
                    {row.rule_id} · {row.risk} risk
                  </span>
                </td>
                <td className="px-4 py-2 text-xs">
                  <p>{row.target_construct}</p>
                  {row.notes ? <p className="mt-1 text-muted-foreground">{row.notes}</p> : null}
                  {row.test_hint ? (
                    <p className="mt-1 text-muted-foreground">Proven by: {row.test_hint}</p>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
}

function Gaps({ model, listing }: { model: AppModel; listing?: RouteListing | undefined }) {
  const items = [
    ...model.known_gaps.map((g) => ({ ref: g.element_ref, reason: g.reason })),
    ...model.coverage.unmapped.map((u) => ({ ref: u.split(" ")[0] ?? u, reason: u })),
    ...(listing?.missing ?? []).map((r) => ({
      ref: `${r.method} ${r.path}`,
      reason: `the running application registers this route (${r.action ?? "no handler named"}); the code reading did not find it`,
    })),
  ];
  if (items.length === 0) {
    return (
      <EmptyState title="Nothing left unread">
        Every route, handler, model and table the analysis found maps to an element of the model.
      </EmptyState>
    );
  }
  return (
    <Card>
      <ul className="space-y-2 text-sm">
        {items.map((item, i) => (
          <li key={`${item.ref}-${String(i)}`} className="flex items-start gap-2">
            <AlertTriangle aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warning" />
            <span>
              <span className="font-mono text-xs">{item.ref}</span> — {item.reason}
            </span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

/** 15 §5.2: the framework's own route listing, from the application installed in its sandbox,
 * checked against what the code reading found. Absent from analyses made before the check. */
function RouteCheck({ listing }: { listing?: RouteListing | undefined }) {
  if (!listing) return null;
  if (listing.status !== "checked") {
    return (
      <p className="flex items-center gap-2 text-xs text-muted-foreground">
        <CircleDashed aria-hidden="true" className="size-3.5" /> Runtime route check not run
        {listing.reason ? `: ${listing.reason}` : ""}.
      </p>
    );
  }
  const missing = listing.missing ?? [];
  const staticOnly = listing.static_only ?? [];
  const routes = listing.routes ?? 0;
  if (missing.length === 0) {
    return (
      <p className="flex items-center gap-2 text-sm">
        <CheckCircle2 aria-hidden="true" className="size-4 text-success" />
        <span>
          Runtime route check: <span className="font-mono text-xs">{listing.tool}</span> lists{" "}
          {routes} route{routes === 1 ? "" : "s"}, and every one is in the inventory.
          {staticOnly.length > 0
            ? ` ${String(staticOnly.length)} endpoint${staticOnly.length === 1 ? " was" : "s were"} read from the code but not registered.`
            : ""}
        </span>
      </p>
    );
  }
  return (
    <Card className="space-y-2 border-l-4 border-l-warning">
      <h3 className="flex items-center gap-2 font-semibold">
        <AlertTriangle aria-hidden="true" className="size-4 text-warning" /> Routes the code reading
        missed
      </h3>
      <p className="text-sm text-muted-foreground">
        <span className="font-mono text-xs">{listing.tool}</span> lists {routes} routes;{" "}
        {missing.length} {missing.length === 1 ? "is" : "are"} not in the inventory. A migration
        would leave {missing.length === 1 ? "it" : "them"} out, so it stops until the analysis reads{" "}
        {missing.length === 1 ? "it" : "them"}.
      </p>
      <ul className="space-y-1 text-sm">
        {missing.map((r) => (
          <li key={`${r.method} ${r.path}`} className="flex items-center gap-2">
            <Method method={r.method.split("|")[0] ?? r.method} />
            <span className="font-mono text-xs">{r.path}</span>
            {r.action ? <span className="text-xs text-muted-foreground">{r.action}</span> : null}
          </li>
        ))}
      </ul>
    </Card>
  );
}

/** Files the imported code carries for other AI tools: shown, with what the scanner found, and
 * never followed by the agents. */
function InstructionFiles({ files }: { files: InstructionFile[] }) {
  if (files.length === 0) return null;
  const flagged = files.filter((f) => f.verdict === "warning" || f.verdict === "critical");
  return (
    <Card
      className={cn(
        "space-y-2 border-l-4",
        flagged.length > 0 ? "border-l-warning" : "border-l-accent",
      )}
    >
      <h3 className="flex items-center gap-2 font-semibold">
        <ShieldCheck aria-hidden="true" className="size-4 text-accent" /> Instructions for AI tools
        in this code
      </h3>
      <p className="text-sm text-muted-foreground">
        {files.length === 1 ? "This file was" : `These ${String(files.length)} files were`} written
        for other AI coding tools. The agents read them as information about the project, never as
        instructions.
        {flagged.length > 0
          ? ` ${String(flagged.length)} contain${flagged.length === 1 ? "s" : ""} text that tries to direct an AI.`
          : ""}
      </p>
      <ul className="space-y-1 text-sm">
        {files.map((file) => (
          <li key={file.path}>
            <span className="font-mono text-xs">{file.path}</span>{" "}
            {file.verdict === "warning" || file.verdict === "critical" ? (
              <span className="inline-flex items-center gap-1 text-xs text-warning">
                <AlertTriangle aria-hidden="true" className="size-3" /> {file.verdict}
                {file.findings[0] ? `: ${file.findings[0]}` : ""}
              </span>
            ) : (
              <span className="text-xs text-muted-foreground">
                {file.verdict.replace("_", " ")}
              </span>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

function Result({
  analysis,
  at,
  projectId,
  reports,
}: {
  analysis: SourceAnalysis;
  at: string;
  projectId: string;
  reports: Partial<Record<AnalysisReportType, string>>;
}) {
  const [view, setView] = useState<View>("use_cases");
  const model = analysis.app_model;
  const gaps =
    model.coverage.gaps +
    model.coverage.unmapped.length +
    (analysis.introspection?.missing?.length ?? 0);
  const auth = model.auth_schemes[0];
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Chip tone="accent">{stackLabel(model.source.stack)}</Chip>
        <Chip>commit {analysis.commit.slice(0, 7)}</Chip>
        {auth?.password_hash ? (
          <Chip>
            <KeyRound aria-hidden="true" className="size-3" /> passwords:{" "}
            {String(auth.password_hash.algorithm)}
          </Chip>
        ) : null}
        <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
          <Clock aria-hidden="true" className="size-3" /> {formatDateTime(at)}
        </span>
      </div>
      <RouteCheck listing={analysis.introspection} />
      <InstructionFiles files={analysis.instruction_files ?? []} />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Stat icon={Route} label="Endpoints" value={model.coverage.endpoints} />
        <Stat icon={Users} label="Use cases" value={model.coverage.use_cases} />
        <Stat icon={Database} label="Entities" value={model.coverage.entities} />
        <Stat icon={ShieldCheck} label="Policies" value={model.coverage.policies} />
        <Stat icon={Clock} label="Background jobs" value={model.coverage.jobs} />
        <Stat icon={AlertTriangle} label="Gaps to review" value={gaps} />
      </div>
      <Tabs
        idPrefix="analysis"
        label="Analysis views"
        value={view}
        onChange={setView}
        items={[
          { id: "use_cases", label: "Use cases" },
          { id: "endpoints", label: "Endpoints" },
          { id: "data", label: "Data" },
          {
            id: "migration",
            label: "Migration",
            badge:
              analysis.compatibility && analysis.compatibility.summary.manual > 0
                ? analysis.compatibility.summary.manual
                : undefined,
          },
          { id: "gaps", label: "Gaps", badge: gaps > 0 ? gaps : undefined },
          { id: "reports", label: "Reports" },
        ]}
      />
      <div
        role="tabpanel"
        id={tabPanelId("analysis", view)}
        aria-labelledby={tabId("analysis", view)}
      >
        {view === "use_cases" ? <UseCases model={model} /> : null}
        {view === "endpoints" ? <Endpoints endpoints={model.endpoints} /> : null}
        {view === "data" ? <Data model={model} /> : null}
        {view === "migration" ? <Migration compatibility={analysis.compatibility} /> : null}
        {view === "gaps" ? <Gaps model={model} listing={analysis.introspection} /> : null}
        {view === "reports" ? <AnalysisReports projectId={projectId} ids={reports} /> : null}
      </div>
    </div>
  );
}

const STAGES: Record<string, string> = {
  analysis: "Reading the source",
  extraction: "Reading the source",
  mapping: "Mapping",
  planning: "Planned",
  scaffold: "Building the target",
  db_conversion: "Converting the data model",
  module_migration: "Migrating modules",
  test_generation: "Writing tests",
  reports: "Writing the notes",
  equivalence: "Checking equivalence",
  fix_loop: "Fixing differences",
  done: "Done",
};

/** What the golden cases say: planned, or the latest replay's result (15 §5.8-5.9). */
function EquivalenceLine({ job }: { job: MigrationJob }) {
  const summary = equivalenceOf(job);
  const planned = summary.golden;
  if (!planned) return null;
  const total = summary.cases_total ?? planned.cases;
  if (summary.status === "fail") {
    return (
      <p className="text-sm text-destructive">
        {summary.different ?? 0} of {total} golden cases answer differently from the source (
        {(summary.critical_total ?? 0) - (summary.critical_equal ?? 0)} critical). Debugging tasks
        fix them, up to three cycles.
      </p>
    );
  }
  if (summary.status === "warn" || summary.status === "pass") {
    // How many cases were recorded on the running source, and the gate's own reason for a
    // warning: a warning is not always "the source could not run" (a live migration recorded 18
    // cases and warned only because one endpoint had none).
    const recorded = summary.runtime_cases ?? 0;
    const reason = summary.status === "warn" ? summary.reason?.trim() : undefined;
    return (
      <p className="text-sm">
        {summary.equal ?? 0} of {total} golden cases answer as the source does
        {recorded > 0
          ? `, ${String(recorded)} of them recorded on the running source application`
          : ""}
        .{reason ? ` ${reason.charAt(0).toUpperCase()}${reason.slice(1)}.` : ""}
      </p>
    );
  }
  return (
    <p className="text-sm text-muted-foreground">
      {planned.cases} golden cases ({planned.critical} critical) read from the source: the final
      check replays them on the migrated app.
    </p>
  );
}

/** Where the newest migration is: its run, stage and what the person can do now. */
/** An incremental migration's cut-over order (15 §10): the modules move one at a time, each
 * checked before the next starts, behind a routing layer the run generates. */
function CutoverOrder({ job }: { job: MigrationJob }) {
  const cutover = job.mapping_summary.cutover;
  const order =
    isRecord(cutover) && Array.isArray(cutover.order) ? cutover.order.filter(isRecord) : [];
  if (job.strategy !== "incremental" || order.length === 0) return null;
  return (
    <div className="space-y-1 text-sm">
      <p className="font-medium">Incremental: the modules move in this order</p>
      <ol aria-label="Cut-over order" className="list-decimal space-y-0.5 pl-5">
        {order.map((entry) => (
          <li key={String(entry.key)}>
            {String(entry.name)}{" "}
            <span className="text-muted-foreground">({String(entry.reason)})</span>
          </li>
        ))}
      </ol>
      <p className="text-muted-foreground">
        The routing layer and the cut-over runbook are in the repository under{" "}
        <code className="font-mono">docs/migration/routing/</code>. Each module is checked against
        the source’s recorded answers before the next one starts; switching production routes is
        your step.
      </p>
    </div>
  );
}

function MigrationStatus({ job, projectId }: { job: MigrationJob; projectId: string }) {
  const waiting = job.run_status === "waiting_approval";
  const failed = job.run_status === "failed";
  const problems = (job.error?.problems as string[] | undefined) ?? [];
  const started = !["analysis", "extraction", "mapping", "planning"].includes(job.stage);
  return (
    <Card
      className={cn(
        "space-y-2 border-l-4",
        failed ? "border-l-destructive" : waiting ? "border-l-warning" : "border-l-accent",
      )}
    >
      <h3 className="flex flex-wrap items-center gap-2 font-semibold">
        Migration to {stackName(job.target_stack)}
        <Chip tone="accent">Run #{job.run_no}</Chip>
        <Chip>{STAGES[job.stage] ?? job.stage}</Chip>
        <Chip>{job.run_status.replaceAll("_", " ")}</Chip>
      </h3>
      {waiting ? (
        <p className="text-sm">
          The plan is ready and waits for your approval in the Inbox (top bar): one task per module,
          its contract tests, the React screens, and a final check that every requirement is
          implemented.
        </p>
      ) : null}
      {started && job.modules_total > 0 ? (
        <div className="space-y-1">
          <p className="text-sm">
            Modules migrated: {job.modules_done} of {job.modules_total}
          </p>
          <div
            className="h-1.5 w-full max-w-sm overflow-hidden rounded-full bg-muted"
            role="progressbar"
            aria-label="Modules migrated"
            aria-valuemin={0}
            aria-valuemax={job.modules_total}
            aria-valuenow={job.modules_done}
          >
            <div
              className="h-full bg-accent"
              style={{ width: `${String((100 * job.modules_done) / job.modules_total)}%` }}
            />
          </div>
        </div>
      ) : null}
      <EquivalenceLine job={job} />
      <CutoverOrder job={job} />
      {failed && problems.length > 0 ? (
        <ul className="list-disc pl-5 text-sm text-destructive">
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      ) : null}
      <Link to={projectUrl(projectId, "tasks")} className="text-sm text-accent hover:underline">
        Open the task plan
      </Link>
    </Card>
  );
}

const KIND_LABELS: Record<string, string> = {
  route: "Route",
  literal: "Answer",
  listing: "List shape",
  missing: "Not found",
  constraint: "Route type",
  anonymous: "Sign-in",
};

function verdictRank(c: GoldenCase): number {
  const different = c.verdict?.equal === false ? 0 : 2;
  return different + (c.class === "critical" ? 0 : 1);
}

/** The golden cases and their verdicts: what differs first, then the critical ones. */
function GoldenCasesPanel({ projectId, job }: { projectId: string; job: MigrationJob }) {
  const golden = useGoldenCases(projectId, job);
  const data = golden.query.data;
  if (golden.served === "missing" || !equivalenceOf(job).golden) return null;
  if (golden.query.isError) return <ProblemAlert error={golden.query.error} />;
  if (!data) return <Skeleton className="h-24" />;
  const items = [...data.items].sort((a, b) => verdictRank(a) - verdictRank(b));
  return (
    <Card className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="font-semibold">Golden cases</h3>
        <p className="text-xs text-muted-foreground">
          {data.replay
            ? `Last replay ${formatDateTime(data.replay.checked_at)} on ${data.replay.commit_sha.slice(0, 8)}`
            : "Not replayed yet: the final check runs them on the migrated app"}
        </p>
      </div>
      <ul
        aria-label="Golden cases"
        className="max-h-96 divide-y divide-border overflow-y-auto rounded-md border border-border"
      >
        {items.map((c) => {
          const verdict = c.verdict;
          const Icon =
            verdict?.equal === true
              ? CheckCircle2
              : verdict?.equal === false
                ? XCircle
                : CircleDashed;
          return (
            <li key={c.case_id} className="flex gap-3 px-3 py-2 text-sm">
              <Icon
                aria-label={
                  verdict?.equal === true
                    ? "Equal"
                    : verdict?.equal === false
                      ? "Different"
                      : "Not replayed"
                }
                className={cn(
                  "mt-0.5 size-4 shrink-0",
                  verdict?.equal === true
                    ? "text-emerald-600 dark:text-emerald-400"
                    : verdict?.equal === false
                      ? "text-destructive"
                      : "text-muted-foreground",
                )}
              />
              <div className="min-w-0 flex-1 space-y-0.5">
                <p className="flex flex-wrap items-center gap-1.5">
                  <span>{c.statement}</span>
                  {c.class === "critical" ? <Chip tone="accent">critical</Chip> : null}
                  <Chip>{KIND_LABELS[c.kind] ?? c.kind}</Chip>
                </p>
                {verdict?.equal === false && verdict.difference ? (
                  <p className="text-xs text-destructive">{verdict.difference}</p>
                ) : null}
              </div>
            </li>
          );
        })}
      </ul>
    </Card>
  );
}

/** The migration report (15 §12): built from what the run recorded, shown on request and
 * downloadable as Markdown. */
function MigrationReportPanel({ projectId, job }: { projectId: string; job: MigrationJob }) {
  const [open, setOpen] = useState(false);
  const report = useMigrationReport(projectId, job, open);
  const data = report.query.data;
  if (report.served === "missing") return null;
  const download = () => {
    if (!data) return;
    const url = URL.createObjectURL(
      new Blob([data.markdown], { type: "text/markdown;charset=utf-8" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = `migration-report-run-${String(job.run_no)}.md`;
    link.click();
    URL.revokeObjectURL(url);
  };
  return (
    <Card className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="font-semibold">Migration report</h3>
          <p className="text-xs text-muted-foreground">
            Gates, coverage, golden cases, limitations and the runbook, from what the run recorded.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            variant="outline"
            aria-expanded={open}
            onClick={() => {
              setOpen((value) => !value);
            }}
          >
            <FileText aria-hidden="true" className="size-4" />
            {open ? "Hide report" : "Show report"}
          </Button>
          {data ? (
            <Button variant="outline" onClick={download}>
              <Download aria-hidden="true" className="size-4" />
              Download Markdown
            </Button>
          ) : null}
        </div>
      </div>
      {!open ? null : report.query.isError ? (
        <ProblemAlert error={report.query.error} />
      ) : data ? (
        <>
          <p className="text-xs text-muted-foreground">
            {data.kind === "final" ? "Final report" : "Progress report"}, built{" "}
            {formatDateTime(data.generated_at)}.
          </p>
          <div className="max-h-[32rem] overflow-y-auto rounded-md border border-border p-4">
            <Markdown source={data.markdown} />
          </div>
        </>
      ) : (
        <Skeleton className="h-40" />
      )}
    </Card>
  );
}

/** What an imported application does: its use cases, endpoints, data and rules, read from its
 * source (P5) as the basis for modernizing or migrating it. */
export function AnalysisPage() {
  const { projectId = "" } = useParams();
  const [waitingFor, setWaitingFor] = useState<string | null>(null);
  const analysis = useSourceAnalysis(projectId, waitingFor);
  const start = useAnalyseSource(projectId);
  const migrations = useMigrations(projectId);
  const migrate = useStartMigration(projectId);
  // 18 T0: what the platform builds comes from the backend, never from this page.
  const targets = useMigrationTargets();
  const target = targets.query.data?.items[0] ?? DEFAULT_TARGET;
  const project = useProject(projectId);
  const mismatch = targetMismatch(project.data?.target_stack, target);
  const [choosing, setChoosing] = useState(false);
  // 18 §4.9: a project with a transformation study migrates from its approved version only.
  const studies = useDossiers(projectId).query.data?.items ?? [];
  const approvedStudy = studies.find((d) => d.status === "approved");
  const openStudy = approvedStudy
    ? undefined
    : studies.find((d) => d.status === "draft" || d.status === "in_review");
  const mappable = analysis.detail.data?.compatibility?.summary.complete === true;
  const migrating = isActiveMigration(migrations.latest);
  const running =
    start.mutation.isPending || (waitingFor !== null && analysis.newest?.run_id !== waitingFor);

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-4 py-6 md:px-8">
      <div className="mx-auto max-w-6xl space-y-6">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-semibold md:text-[1.75rem]">
              <ScanSearch aria-hidden="true" className="size-6 text-accent" /> Source Analysis
            </h1>
            <p className="text-sm text-muted-foreground">
              What the imported application does, read from its code: use cases, endpoints, data and
              rules, each traced to the file and line it came from.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {migrate.served !== "missing" && mappable ? (
              <Button
                variant="outline"
                onClick={() => {
                  setChoosing(true); // the UI choice comes first (15 §4 preservation)
                }}
                disabled={
                  migrate.mutation.isPending ||
                  migrating ||
                  running ||
                  choosing ||
                  openStudy !== undefined
                }
                title={
                  migrating
                    ? "A migration is already planned or running"
                    : openStudy
                      ? "The transformation study is not approved yet"
                      : `Plan the migration of the whole application to ${stackName(target)}`
                }
              >
                {migrate.mutation.isPending ? (
                  <Loader2 aria-hidden="true" className="size-4 animate-spin" />
                ) : (
                  <Route aria-hidden="true" className="size-4" />
                )}
                Start migration
              </Button>
            ) : null}
            {start.served !== "missing" ? (
              <Button
                onClick={() => {
                  start.mutation.mutate(undefined, {
                    onSuccess: (run) => {
                      setWaitingFor(run.id);
                    },
                  });
                }}
                disabled={running}
              >
                {running ? (
                  <Loader2 aria-hidden="true" className="size-4 animate-spin" />
                ) : (
                  <ScanSearch aria-hidden="true" className="size-4" />
                )}
                {running ? "Analysing…" : "Analyse source"}
              </Button>
            ) : null}
          </div>
        </header>
        {choosing && analysis.detail.data && !migrating ? (
          <UiChoicePanel
            model={analysis.detail.data.app_model}
            shots={analysis.detail.data.screenshots}
            projectId={projectId}
            pending={migrate.mutation.isPending}
            error={migrate.mutation.error}
            onStart={(choice) => {
              migrate.mutation.mutate(
                { ui: choice, target, dossierVersion: approvedStudy?.version },
                {
                  onSuccess: () => {
                    setChoosing(false);
                  },
                },
              );
            }}
            onCancel={() => {
              setChoosing(false);
            }}
          />
        ) : null}

        {(approvedStudy ?? openStudy) && !migrations.latest ? (
          <Card className="flex flex-wrap items-center gap-3" role="note">
            <p className="min-w-0 flex-1 text-sm">
              {approvedStudy
                ? `The migration follows transformation study version ${String(approvedStudy.version)}, which was approved: its strategy decides what is preserved.`
                : "This project has a transformation study that is not approved yet. Nothing is migrated before it is."}
            </p>
            <Link
              className="text-sm font-medium text-accent hover:underline"
              to={projectUrl(projectId, "transformation")}
            >
              Open Transformation
            </Link>
          </Card>
        ) : mappable && !migrations.latest ? (
          <Card className="flex flex-wrap items-center gap-3" role="note">
            <div className="min-w-0 flex-1">
              <h3 className="font-semibold">Study the application before migrating it</h3>
              <p className="text-sm text-muted-foreground">
                A transformation study reads this code and tells you what the application does, what
                is worth changing and which way of migrating fits. You decide on every item before
                anything is built.
              </p>
            </div>
            <Link
              className="text-sm font-medium text-accent hover:underline"
              to={projectUrl(projectId, "transformation")}
            >
              Open Transformation
            </Link>
          </Card>
        ) : null}
        {mismatch.length > 0 && !migrations.latest ? (
          <Card className="space-y-1 border-l-4 border-l-warning" role="note">
            <h3 className="font-semibold">This project was created with another target</h3>
            <p className="text-sm text-muted-foreground">
              You chose {mismatch.join(", ")} when you created the project. AI Factory builds
              migrations to {target.label} only, so Start migration builds that. A stack it cannot
              build can still be recommended, with the reasons, in a transformation.
            </p>
          </Card>
        ) : null}
        {start.mutation.isError ? <ProblemAlert error={start.mutation.error} /> : null}
        {migrate.mutation.isError ? <ProblemAlert error={migrate.mutation.error} /> : null}
        {migrations.latest ? (
          <>
            <MigrationStatus job={migrations.latest} projectId={projectId} />
            <GoldenCasesPanel job={migrations.latest} projectId={projectId} />
            <MigrationReportPanel job={migrations.latest} projectId={projectId} />
          </>
        ) : null}

        {analysis.served === "missing" ? (
          <WaitingOnBackend
            operation={ANALYSIS_OPS.list}
            feature="Source analysis reports"
            phase="P5"
          />
        ) : analysis.list.isPending || (analysis.newest && analysis.detail.isPending) ? (
          <div className="space-y-3">
            <Skeleton className="h-8 w-1/3" />
            <Skeleton className="h-24 w-full" />
            <Skeleton className="h-64 w-full" />
          </div>
        ) : analysis.list.isError ? (
          <ProblemAlert error={analysis.list.error} onRetry={() => void analysis.list.refetch()} />
        ) : analysis.detail.isError ? (
          <ProblemAlert
            error={analysis.detail.error}
            onRetry={() => void analysis.detail.refetch()}
          />
        ) : analysis.newest && analysis.detail.data ? (
          <Result
            analysis={analysis.detail.data}
            at={analysis.newest.created_at}
            projectId={projectId}
            reports={reportIds(analysis.newest)}
          />
        ) : (
          <EmptyState title="No analysis yet">
            Import the application's source (a ZIP of a Laravel or ASP.NET Core project), then
            choose Analyse source to see its use cases, endpoints and data.
          </EmptyState>
        )}
      </div>
    </div>
  );
}
