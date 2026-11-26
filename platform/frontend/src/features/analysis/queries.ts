/** The source analysis of an imported application (P5): the newest `source_analysis` report
 * (13 §2.24) and starting a new one (`POST …/analyze` with `include_repository`). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type { Operation } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";
import { newIdempotencyKey, projectPath, request } from "@/api/request";
import type { Run } from "@/api/contract";
import { useRefreshOn } from "@/features/execution/revisions";
import { canRequest, useServed } from "@/features/files/served";

export type Report = Schemas["ReportOut"];

export const ANALYSIS_OPS = {
  list: "GET /api/v1/projects/{project_id}/reports",
  detail: "GET /api/v1/projects/{project_id}/reports/{report_id}",
  analyze: "POST /api/v1/projects/{project_id}/analyze",
  migrations: "GET /api/v1/projects/{project_id}/migrations",
  migrate: "POST /api/v1/projects/{project_id}/migrate",
  goldenCases: "GET /api/v1/projects/{project_id}/migrations/{migration_job_id}/golden-cases",
  report: "GET /api/v1/projects/{project_id}/migrations/{migration_job_id}/report",
  uiLayouts: "GET /api/v1/migration/ui-layouts",
  targets: "GET /api/v1/migration/targets",
} as const satisfies Record<string, Operation>;

export type MigrationReport = Schemas["MigrationReportOut"];

export type MigrationJob = Schemas["MigrationJobOut"];
export type GoldenCases = Schemas["GoldenCasesOut"];
export type GoldenCase = Schemas["GoldenCaseOut"];

/** A migration job's `equivalence_summary`: the golden cases planned and, once the final
 * checkpoint replayed them, the latest result (15 §5.9). */
export interface EquivalenceSummary {
  status?: "planned" | "pass" | "warn" | "fail" | "not_run" | "error";
  reason?: string | null;
  golden?: { cases: number; critical: number; by_kind: Record<string, number> };
  cases_total?: number;
  equal?: number;
  different?: number;
  unverified?: number;
  critical_total?: number;
  critical_equal?: number;
  runtime_cases?: number;
}

export function equivalenceOf(job: MigrationJob): EquivalenceSummary {
  return job.equivalence_summary;
}

/** Runs that have not ended: the migration's plan is being made, waits, or is being built. */
const ACTIVE_RUN = new Set(["queued", "running", "paused", "waiting_approval", "budget_exhausted"]);

export function isActiveMigration(job: MigrationJob | null | undefined): boolean {
  return job != null && ACTIVE_RUN.has(job.run_status);
}

/** The parts of the AppModel (15 §6) the page shows. */
export interface Provenance {
  source_refs: string[];
  extractor: string;
  confidence: number;
}

export interface Endpoint {
  id: string;
  method: string;
  path: string;
  handler: string | null;
  auth: { scheme: string | null; required: boolean };
  authorization: string[];
  roles?: string[];
  request?: { content_type: string; schema_ref: string };
  side_effects: string[];
  module?: string;
  provenance: Provenance;
}

export interface Field {
  name: string;
  type: string;
  nullable: boolean;
  pk?: boolean;
  unique?: boolean;
  max_length?: number;
  precision?: number;
  scale?: number;
  semantic?: string;
  references?: { table?: string; entity?: string; column: string; on_delete?: string };
}

export interface Entity {
  id: string;
  name: string;
  table: string;
  fields: Field[];
  relations: { name: string; kind: string; target: string | null; fk: string | null }[];
  constraints: { kind: string; fields: string[] }[];
  provenance: Provenance;
}

export interface UseCase {
  id: string;
  statement: string;
  endpoint: string;
  actor: string;
  authorization: string[];
  validation: string | null;
}

/** A page the source renders, read from its view template (AppModel 1.3.0). */
export interface Screen {
  id: string;
  name: string;
  endpoint_id: string;
  view: string;
  template: string;
  layout_id: string | null;
  heading: string | null;
  fields: { name: string; type: string; label: string | null; required: boolean }[];
  actions: { label: string; method?: string; target?: string | null }[];
}

/** A template the source's pages extend, with its navigation (AppModel 1.3.0). */
export interface SourceLayout {
  id: string;
  view: string;
  template: string;
  title: string | null;
  navigation: { label: string; target: string }[];
}

export interface AppModel {
  source: { stack: string; commit: string | null };
  /** Absent in analyses made before AppModel 1.3.0. */
  screens?: Screen[];
  layouts?: SourceLayout[];
  modules: { id: string; name: string; element_ids: string[]; use_cases: UseCase[] }[];
  entities: Entity[];
  endpoints: Endpoint[];
  schemas: { id: string; name: string; json_schema: Record<string, unknown> }[];
  auth_schemes: { id: string; kind: string; password_hash?: Record<string, unknown> }[];
  policies: { id: string; action: string; rule: string; subject: string | null }[];
  roles: { id: string; name: string }[];
  jobs: { id: string; name: string; trigger: string; cron?: string | null }[];
  framework_tables: { id: string; table: string }[];
  known_gaps: { element_ref: string; reason: string }[];
  coverage: {
    endpoints: number;
    entities: number;
    schemas: number;
    policies: number;
    jobs: number;
    use_cases: number;
    gaps: number;
    unmapped: string[];
  };
}

/** A file written to instruct AI coding tools, found in the imported code (P5 E5.6). */
export interface InstructionFile {
  path: string;
  verdict: "clean" | "warning" | "critical" | "not_scanned";
  findings: string[];
}

/** How one AppModel element maps to the target stack (15 §5.3). */
export interface CompatibilityRow {
  element_id: string;
  kind: string;
  name: string;
  mapping_status: "direct" | "adapted" | "manual" | "unsupported";
  rule_id: string;
  target_construct: string;
  notes: string;
  test_hint: string;
  risk: "low" | "medium" | "high";
}

export interface Compatibility {
  pair: string;
  target: string;
  rows: CompatibilityRow[];
  summary: {
    direct: number;
    adapted: number;
    manual: number;
    unsupported: number;
    elements: number;
    high_risk: number;
    unclassified: string[];
    complete: boolean;
  };
}

/** The framework's own route listing checked against the model (15 §5.2). */
export interface RouteListing {
  status: "checked" | "not_checked";
  reason?: string | null;
  tool?: string;
  routes?: number;
  covered?: number;
  complete?: boolean;
  /** Routes the running application registers that the model lacks. */
  missing?: { method: string; path: string; action?: string | null; name?: string | null }[];
  /** Endpoints read from the code that the framework does not list. */
  static_only?: { endpoint_id: string; method: string; path: string }[];
}

/** The source's pages as a browser showed them, taken while the analysis ran it. */
export interface SourceScreenshots {
  status: "taken" | "not_taken";
  reason?: string | null;
  pages?: {
    key: string;
    path: string;
    status: number | null;
    title: string | null;
    error: string | null;
    artifact_id?: string;
  }[];
}

/** Where a screenshot is served (the session cookie authorizes it). */
export function screenshotUrl(projectId: string, artifactId: string): string {
  return projectPath(projectId, `/screenshots/ta_${artifactId}`);
}

export interface SourceAnalysis {
  stack: string;
  commit: string;
  /** Absent in analyses made before the field existed. */
  instruction_files?: InstructionFile[];
  /** How the application maps to FastAPI + React; null when the stack has no catalogue. */
  compatibility?: Compatibility | null;
  /** Absent in analyses made before the runtime check existed. */
  introspection?: RouteListing;
  /** Screenshots of the source's pages (P6 UI slice 2); absent in older analyses. */
  screenshots?: SourceScreenshots;
  detected: { stack: string; language: string; version: string | null }[];
  app_model: AppModel;
}

function key(projectId: string) {
  return ["project", projectId, "source-analysis"] as const;
}

/** The newest source analysis report with its content; `null` when there is none yet.
 * `waitingFor` (a run id) polls until that run's report arrives. */
export function useSourceAnalysis(projectId: string, waitingFor: string | null) {
  const served = useServed(ANALYSIS_OPS.list);
  useRefreshOn("requirements", key(projectId)); // run.analysis_ready
  const list = useQuery({
    queryKey: [...key(projectId), "list"],
    queryFn: async ({ signal }) =>
      (
        await call(
          api.GET("/api/v1/projects/{project_id}/reports", {
            params: {
              path: { project_id: projectId },
              query: { type: "source_analysis", limit: 1 },
            },
            signal,
          }),
        )
      ).items,
    enabled: canRequest(served) && projectId !== "",
    refetchInterval: (query) =>
      waitingFor !== null && query.state.data?.[0]?.run_id !== waitingFor ? 4000 : false,
  });
  const newest = list.data?.[0] ?? null;
  const detail = useQuery({
    queryKey: [...key(projectId), "detail", newest?.id],
    queryFn: async ({ signal }) =>
      (
        await call(
          api.GET("/api/v1/projects/{project_id}/reports/{report_id}", {
            params: { path: { project_id: projectId, report_id: newest?.id ?? "" } },
            signal,
          }),
        )
      ).content as SourceAnalysis,
    enabled: newest !== null,
    staleTime: Infinity, // a report never changes
  });
  return { served, list, newest, detail };
}

/** The analysis reports of 15 §15 that need no model, in the order the page lists them. */
export const ANALYSIS_REPORTS = [
  { type: "feature_inventory", label: "Features" },
  { type: "api_inventory", label: "API" },
  { type: "db_inventory", label: "Database" },
  { type: "dependency_inventory", label: "Dependencies" },
  { type: "architecture_report", label: "Architecture" },
  { type: "security_report", label: "Security" },
  { type: "tech_debt_report", label: "Technical debt" },
  { type: "code_quality_report", label: "Code quality" },
] as const;

export type AnalysisReportType = (typeof ANALYSIS_REPORTS)[number]["type"];

/** One analysis report's content: its summary, what it did not check and why, and its own
 * sections (findings, tables, features...). */
export interface AnalysisReport {
  report_type: AnalysisReportType;
  summary: Record<string, unknown>;
  not_checked: { what: string; why: string }[];
  [section: string]: unknown;
}

/** The reports a source analysis stored beside it (`metadata.reports`: type → artifact id). */
export function reportIds(report: Report | null): Partial<Record<AnalysisReportType, string>> {
  const metadata = (report?.metadata ?? {}) as { reports?: Record<string, string> };
  return metadata.reports ?? {};
}

export function useAnalysisReport(projectId: string, artifactId: string | undefined) {
  return useQuery({
    queryKey: [...key(projectId), "analysis-report", artifactId],
    queryFn: async ({ signal }) =>
      (
        await call(
          api.GET("/api/v1/projects/{project_id}/reports/{report_id}", {
            params: { path: { project_id: projectId, report_id: `ta_${artifactId ?? ""}` } },
            signal,
          }),
        )
      ).content as AnalysisReport,
    enabled: artifactId !== undefined && projectId !== "",
    staleTime: Infinity, // a report never changes
  });
}

export function useAnalyseSource(projectId: string) {
  const client = useQueryClient();
  const served = useServed(ANALYSIS_OPS.analyze);
  return {
    served,
    mutation: useMutation({
      mutationFn: () =>
        request<Run>("POST", projectPath(projectId, "/analyze"), {
          idempotencyKey: newIdempotencyKey(),
          body: { include_repository: true },
        }),
      onSettled: () => client.invalidateQueries({ queryKey: ["project", projectId] }),
    }),
  };
}

/** The project's migration jobs, newest first; polled while the newest one is active. */
export function useMigrations(projectId: string) {
  const served = useServed(ANALYSIS_OPS.migrations);
  const query = useQuery({
    queryKey: [...key(projectId), "migrations"],
    queryFn: async ({ signal }) =>
      (
        await call(
          api.GET("/api/v1/projects/{project_id}/migrations", {
            params: { path: { project_id: projectId } },
            signal,
          }),
        )
      ).items,
    enabled: canRequest(served) && projectId !== "",
    refetchInterval: (state) => (isActiveMigration(state.state.data?.[0]) ? 5000 : false),
  });
  return { served, query, latest: query.data?.[0] ?? null };
}

/** The migration's golden cases, each with the latest replay's verdict; fetched again when the
 * job's equivalence result changes. */
export function useGoldenCases(projectId: string, job: MigrationJob | null) {
  const served = useServed(ANALYSIS_OPS.goldenCases);
  const summary = job ? equivalenceOf(job) : null;
  const query = useQuery({
    queryKey: [...key(projectId), "golden", job?.id, summary?.status, summary?.equal],
    queryFn: async ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/migrations/{migration_job_id}/golden-cases", {
          params: { path: { project_id: projectId, migration_job_id: job?.id ?? "" } },
          signal,
        }),
      ),
    enabled: canRequest(served) && projectId !== "" && summary?.golden != null,
  });
  return { served, query };
}

/** The migration report (15 §12) as it stands, fetched when the person opens it and again
 * when the job moves on. */
export function useMigrationReport(projectId: string, job: MigrationJob | null, open: boolean) {
  const served = useServed(ANALYSIS_OPS.report);
  const summary = job ? equivalenceOf(job) : null;
  const query = useQuery({
    queryKey: [
      ...key(projectId),
      "report",
      job?.id,
      job?.stage,
      job?.run_status,
      job?.modules_done,
      summary?.status,
    ],
    queryFn: async ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/migrations/{migration_job_id}/report", {
          params: { path: { project_id: projectId, migration_job_id: job?.id ?? "" } },
          signal,
        }),
      ),
    enabled: open && canRequest(served) && projectId !== "" && job != null,
  });
  return { served, query };
}

/** POST …/migrate: the whole application to FastAPI + React, keeping its behaviour. */
/** How the migrated application's UI looks: as it is, or redesigned in a layout. */
export type UiChoice = { mode: "same" } | { mode: "modernize"; layout: string };

export type UiLayout = Schemas["UiLayoutOut"];

/** The layouts a modernized UI can take (the backend's catalog). */
export function useUiLayouts() {
  const served = useServed(ANALYSIS_OPS.uiLayouts);
  const query = useQuery({
    queryKey: ["migration", "ui-layouts"],
    queryFn: async ({ signal }) => call(api.GET("/api/v1/migration/ui-layouts", { signal })),
    enabled: canRequest(served),
    staleTime: Infinity,
  });
  return { served, query };
}

export type MigrationTarget = Schemas["MigrationTargetOut"];

/** The stacks a migration can be built to (18 T0). The page reads them from the backend, so
 * what it offers and what `POST …/migrate` accepts cannot drift apart. */
export function useMigrationTargets() {
  const served = useServed(ANALYSIS_OPS.targets);
  const query = useQuery({
    queryKey: ["migration", "targets"],
    queryFn: async ({ signal }) => call(api.GET("/api/v1/migration/targets", { signal })),
    enabled: canRequest(served),
    staleTime: Infinity,
  });
  return { served, query };
}

/** What a backend that does not list its targets yet builds (P6). */
export const DEFAULT_TARGET: MigrationTarget = {
  id: "fastapi-react",
  label: "FastAPI + React + PostgreSQL",
  backend: { framework: "fastapi", language: "python" },
  frontend: { framework: "react", language: "typescript" },
  database: { engine: "postgresql" },
};

export interface StartMigration {
  ui: UiChoice;
  /** One of `useMigrationTargets`: the stack the migration is built to. */
  target: MigrationTarget;
  /** The approved transformation dossier the migration follows (18 §4.9), when there is one. */
  dossierVersion?: number | undefined;
}

export function useStartMigration(projectId: string) {
  const client = useQueryClient();
  const served = useServed(ANALYSIS_OPS.migrate);
  return {
    served,
    mutation: useMutation({
      mutationFn: ({ ui, target, dossierVersion }: StartMigration) =>
        request<Run & { migration_job_id: string }>("POST", projectPath(projectId, "/migrate"), {
          idempotencyKey: newIdempotencyKey(),
          body: {
            target: { backend: target.backend, frontend: target.frontend },
            target_database: target.database?.engine ?? null,
            strategy: "complete",
            data_migration: "none",
            scope: "all",
            ui,
            ...(dossierVersion === undefined ? {} : { dossier_version: dossierVersion }),
          },
        }),
      onSettled: () => client.invalidateQueries({ queryKey: ["project", projectId] }),
    }),
  };
}
