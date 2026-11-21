/**
 * The application knowledge base (`aifp/api/v1/knowledge.py`, 17 §4): nine Markdown documents
 * built from the code of the project's current version, with no model and nothing executed. The
 * first request queues the build in the worker; the page polls until it is ready.
 */
import { useQuery } from "@tanstack/react-query";

import { canTry, type Operation, useEndpoint } from "@/api/capabilities";
import { api, ApiProblem, call, csrfHeaders, parseResponse, type Schemas } from "@/api/http";
import { absolute, projectPath, seg } from "@/api/request";

export type Knowledge = Schemas["KnowledgeOut"];
export type KnowledgeDocument = Schemas["KnowledgeDocumentOut"];

export const KNOWLEDGE_OP = "GET /api/v1/projects/{project_id}/knowledge" satisfies Operation;
export const KNOWLEDGE_DOC_OP =
  "GET /api/v1/projects/{project_id}/knowledge/{name}" satisfies Operation;

/** A build takes seconds to a minute: poll while it runs. */
export const KNOWLEDGE_POLL_MS = 4000;

export const knowledgeKeys = {
  base: (projectId: string) => ["project", projectId, "knowledge"] as const,
  document: (projectId: string, commit: string, name: string) =>
    ["project", projectId, "knowledge", commit, name] as const,
};

/** What the summary says the application is made of, for the header chips. */
export interface KnowledgeSummary {
  stack: string[];
  languages: string[];
  kind: string | null;
  counts: { label: string; value: number }[];
  databases: string[];
  services: string[];
  detailedModel: boolean;
  /** What changed since the previous version's knowledge base (E3), by kind. */
  changes: { kind: string; added: number; removed: number }[] | null;
  changesSince: string | null;
}

const CHANGE_LABELS: Record<string, string> = {
  endpoints: "endpoints",
  tables: "tables",
  components: "UI components",
  routes: "routes",
  modules: "modules",
  workflows: "workflows",
  roles: "roles",
  packages: "packages",
  services: "services",
};

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

function count(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function readChanges(value: unknown): KnowledgeSummary["changes"] {
  if (value === null || typeof value !== "object") return null;
  return Object.entries(value as Record<string, unknown>).map(([kind, change]) => {
    const c = (change ?? {}) as Record<string, unknown>;
    return { kind: CHANGE_LABELS[kind] ?? kind, added: count(c.added), removed: count(c.removed) };
  });
}

/** "endpoints +3 −1, tables +1" */
export function changesText(changes: NonNullable<KnowledgeSummary["changes"]>): string {
  if (changes.length === 0) return "nothing the knowledge base tracks changed";
  return changes
    .map(({ kind, added, removed }) =>
      [kind, added > 0 ? `+${String(added)}` : "", removed > 0 ? `−${String(removed)}` : ""]
        .filter(Boolean)
        .join(" "),
    )
    .join(", ");
}

export function readSummary(summary: Knowledge["summary"] | undefined): KnowledgeSummary {
  const s: Record<string, unknown> = summary ?? {};
  return {
    stack: strings(s.stack),
    languages: strings(s.languages),
    kind: typeof s.kind === "string" ? s.kind : null,
    counts: [
      { label: "files", value: count(s.files) },
      { label: "modules", value: count(s.modules) },
      { label: "endpoints", value: count(s.endpoints) },
      { label: "tables", value: count(s.tables) },
      { label: "UI components", value: count(s.components) },
      { label: "design tokens", value: count(s.tokens) },
    ],
    databases: strings(s.databases),
    services: strings(s.services),
    detailedModel: s.detailed_model === true,
    changes: readChanges(s.changes),
    changesSince: typeof s.changes_since === "string" ? s.changes_since : null,
  };
}

export function useKnowledge(projectId: string) {
  const available = useEndpoint(KNOWLEDGE_OP);
  const query = useQuery({
    queryKey: knowledgeKeys.base(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/knowledge", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
    refetchInterval: (q) => (q.state.data?.status === "pending" ? KNOWLEDGE_POLL_MS : false),
  });
  return { available, query };
}

/** One document's Markdown (served as `text/markdown`; errors are problem+json). */
export async function fetchDocument(
  projectId: string,
  name: string,
  signal?: AbortSignal,
): Promise<string> {
  const response = await fetch(absolute(projectPath(projectId, `/knowledge/${seg(name)}`)), {
    method: "GET",
    credentials: "same-origin",
    headers: { Accept: "text/markdown, application/problem+json", ...csrfHeaders("GET") },
    ...(signal ? { signal } : {}),
  });
  if (!response.ok) {
    await parseResponse(response); // throws the problem
    throw new ApiProblem(response.status, null, `HTTP ${String(response.status)}`);
  }
  return response.text();
}

export function useKnowledgeDocument(
  projectId: string,
  commit: string | null,
  name: string | null,
) {
  const available = useEndpoint(KNOWLEDGE_DOC_OP);
  return useQuery({
    queryKey: knowledgeKeys.document(projectId, commit ?? "", name ?? ""),
    queryFn: ({ signal }) => fetchDocument(projectId, name ?? "", signal),
    enabled: canTry(available) && projectId !== "" && commit !== null && name !== null,
    staleTime: Infinity, // a commit's documents never change
  });
}
