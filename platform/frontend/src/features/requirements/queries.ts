/** Requirements, unified specification and traceability (13 §2.14). */
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, useEndpoint } from "@/api/capabilities";
import { isRecord } from "@/api/client";
import { api, call, type Schemas } from "@/api/http";
import { useRefreshOn } from "@/features/execution/revisions";

export type Requirement = Schemas["RequirementOut"];
export type RequirementDetail = Schemas["RequirementDetail"];
export type RequirementPatch = Schemas["RequirementPatch"];
export type RequirementCreate = Schemas["RequirementCreate"];

export interface RequirementFilters {
  kind: Requirement["kind"] | "";
  reqStatus: Requirement["req_status"] | "";
  implStatus: Requirement["impl_status"] | "";
  priority: Requirement["priority"] | "";
  q: string;
}

export const requirementKeys = {
  all: (projectId: string) => ["project", projectId, "requirements"] as const,
  list: (projectId: string, filters: RequirementFilters) =>
    ["project", projectId, "requirements", "list", filters] as const,
  detail: (projectId: string, id: string) =>
    ["project", projectId, "requirements", "detail", id] as const,
  spec: (projectId: string) => ["project", projectId, "requirements", "spec"] as const,
  traceability: (projectId: string) =>
    ["project", projectId, "requirements", "traceability"] as const,
};

const PAGE = 100;

export function useRequirementList(projectId: string, filters: RequirementFilters) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/requirements");
  useRefreshOn("requirements", requirementKeys.all(projectId));
  const query = useInfiniteQuery({
    queryKey: requirementKeys.list(projectId, filters),
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/requirements", {
          params: {
            path: { project_id: projectId },
            query: {
              limit: PAGE,
              // List filters accept several values; the UI picks one of each.
              ...(filters.kind ? { kind: [filters.kind] } : {}),
              ...(filters.reqStatus ? { req_status: [filters.reqStatus] } : {}),
              ...(filters.implStatus ? { impl_status: [filters.implStatus] } : {}),
              ...(filters.priority ? { priority: [filters.priority] } : {}),
              ...(filters.q.trim() ? { q: filters.q.trim() } : {}),
              ...(pageParam ? { cursor: pageParam } : {}),
            },
          },
          signal,
        }),
      ),
    getNextPageParam: (page) => page.next_cursor ?? null,
    enabled: canTry(available) && projectId !== "",
    placeholderData: (previous) => previous,
  });
  return { available, query };
}

export function useRequirement(projectId: string, id: string | null) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/requirements/{requirement_id}");
  return useQuery({
    queryKey: requirementKeys.detail(projectId, id ?? ""),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/requirements/{requirement_id}", {
          params: { path: { project_id: projectId, requirement_id: id ?? "" } },
          signal,
        }),
      ),
    enabled: canTry(available) && id !== null,
  });
}

function useInvalidate(projectId: string) {
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: requirementKeys.all(projectId) });
}

export function useUpdateRequirement(projectId: string) {
  const invalidate = useInvalidate(projectId);
  return useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: RequirementPatch }) =>
      call(
        api.PATCH("/api/v1/projects/{project_id}/requirements/{requirement_id}", {
          params: { path: { project_id: projectId, requirement_id: id } },
          body: patch,
        }),
      ),
    onSettled: invalidate,
  });
}

export function useCreateRequirement(projectId: string) {
  const invalidate = useInvalidate(projectId);
  const available = useEndpoint("POST /api/v1/projects/{project_id}/requirements");
  return {
    available,
    mutation: useMutation({
      mutationFn: (body: RequirementCreate) =>
        call(
          api.POST("/api/v1/projects/{project_id}/requirements", {
            params: { path: { project_id: projectId } },
            body,
          }),
        ),
      onSettled: invalidate,
    }),
  };
}

/** Queue the requirements analyst over ingested documents (spends the project's budget). */
export function useExtractRequirements(projectId: string) {
  const invalidate = useInvalidate(projectId);
  const available = useEndpoint("POST /api/v1/projects/{project_id}/requirements/extract");
  return {
    available,
    mutation: useMutation({
      mutationFn: (force: boolean) =>
        call(
          api.POST("/api/v1/projects/{project_id}/requirements/extract", {
            params: { path: { project_id: projectId } },
            body: { document_ids: null, force },
          }),
        ),
      onSettled: invalidate,
    }),
  };
}

/** Merge duplicates and group conflicts (no model call). */
export function useUnifyRequirements(projectId: string) {
  const invalidate = useInvalidate(projectId);
  const available = useEndpoint("POST /api/v1/projects/{project_id}/requirements/unify");
  return {
    available,
    mutation: useMutation({
      mutationFn: () =>
        call(
          api.POST("/api/v1/projects/{project_id}/requirements/unify", {
            params: { path: { project_id: projectId } },
          }),
        ),
      onSettled: invalidate,
    }),
  };
}

export interface SpecConflict {
  groupId: string;
  requirements: { id: string; reqKey: string; title: string }[];
}

export interface SpecView {
  markdown: string;
  version: number;
  count: number;
  conflicts: SpecConflict[];
  ambiguities: { id: string; reqKey: string; note: string }[];
  sources: { documentId: string; filename: string; docKind: string | null }[];
}

function str(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** `GET /spec` types its lists as plain objects; read them field by field (views.py shapes). */
export function parseSpec(body: Schemas["SpecOut"]): SpecView {
  return {
    markdown: body.markdown,
    version: body.version,
    count: body.requirements_count,
    conflicts: body.conflicts.filter(isRecord).map((c) => ({
      groupId: str(c.conflict_group_id),
      requirements: (Array.isArray(c.requirements) ? c.requirements : [])
        .filter(isRecord)
        .map((r) => ({
          id: str(r.id),
          reqKey: str(r.req_key),
          title: str(r.title),
        })),
    })),
    ambiguities: body.ambiguities
      .filter(isRecord)
      .map((a) => ({ id: str(a.id), reqKey: str(a.req_key), note: str(a.note) })),
    sources: body.sources.filter(isRecord).map((s) => ({
      documentId: str(s.document_id),
      filename: str(s.filename),
      docKind: typeof s.doc_kind === "string" ? s.doc_kind : null,
    })),
  };
}

export function useSpec(projectId: string) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/spec");
  const query = useQuery({
    queryKey: requirementKeys.spec(projectId),
    queryFn: async ({ signal }) =>
      parseSpec(
        await call(
          api.GET("/api/v1/projects/{project_id}/spec", {
            params: { path: { project_id: projectId } },
            signal,
          }),
        ),
      ),
    enabled: canTry(available) && projectId !== "",
  });
  return { available, query };
}

export const TRACE_COLUMNS = ["sources", "tasks", "files", "endpoints", "tests", "gates"] as const;
export type TraceColumn = (typeof TRACE_COLUMNS)[number];

export interface TraceRow {
  id: string;
  reqKey: string;
  kind: string;
  title: string;
  priority: string;
  reqStatus: string;
  implStatus: string;
  cells: Record<TraceColumn, string[]>;
}

export interface Traceability {
  rows: TraceRow[];
  totals: {
    requirements: number;
    withImplementation: number;
    withVerification: number;
    implemented: number;
  };
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

function count(totals: Record<string, unknown>, key: string): number {
  const value = totals[key];
  return typeof value === "number" ? value : 0;
}

export function parseTraceability(body: Schemas["TraceabilityOut"]): Traceability {
  return {
    rows: body.rows.filter(isRecord).map((r) => ({
      id: str(r.id),
      reqKey: str(r.req_key),
      kind: str(r.kind),
      title: str(r.title),
      priority: str(r.priority),
      reqStatus: str(r.req_status),
      implStatus: str(r.impl_status),
      cells: Object.fromEntries(TRACE_COLUMNS.map((c) => [c, strings(r[c])])) as Record<
        TraceColumn,
        string[]
      >,
    })),
    totals: {
      requirements: count(body.totals, "requirements"),
      withImplementation: count(body.totals, "with_implementation"),
      withVerification: count(body.totals, "with_verification"),
      implemented: count(body.totals, "implemented"),
    },
  };
}

export function useTraceability(projectId: string) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/traceability");
  const query = useQuery({
    queryKey: requirementKeys.traceability(projectId),
    queryFn: async ({ signal }) =>
      parseTraceability(
        // JSON by default; the schema is untyped because `?format=csv` returns text/csv.
        (await call(
          api.GET("/api/v1/projects/{project_id}/traceability", {
            params: { path: { project_id: projectId } },
            signal,
          }),
        )) as Schemas["TraceabilityOut"],
      ),
    enabled: canTry(available) && projectId !== "",
  });
  return { available, query };
}

/** Same-origin CSV download of the matrix (formula injection is neutralised by the server). */
export function traceabilityCsvUrl(projectId: string): string {
  return `/api/v1/projects/${encodeURIComponent(projectId)}/traceability?format=csv`;
}

export function canEditRequirements(role: string | null | undefined): boolean {
  return role === "editor" || role === "maintainer";
}
