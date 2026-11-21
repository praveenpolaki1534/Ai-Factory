/** Repository import and Mode B/C run starts (13 §2.8, §2.17). Spec-only today; callers gate them. */
import type { Run } from "@/api/contract";
import { csrfHeaders, parseResponse } from "@/api/http";
import { absolute, newIdempotencyKey, projectPath, request } from "@/api/request";
import type { ModernizeOperation } from "@/features/projects/creation/stacks";

export interface Source {
  id: string;
  kind: string;
  status: string;
  repo_url?: string | null;
  file_count?: number | null;
  error?: string | null;
}

/** The source once its import has ended (`imported`, `rejected` or `failed`), or as it is
 * when `timeoutMs` passes. A ZIP is unpacked by a worker after the upload is accepted. */
export async function waitForImport(
  projectId: string,
  source: Source,
  { timeoutMs = 180_000, intervalMs = 2_000 }: { timeoutMs?: number; intervalMs?: number } = {},
): Promise<Source> {
  let current = source;
  const deadline = Date.now() + timeoutMs;
  while (current.status === "importing" && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
    current = await request<Source>(
      "GET",
      projectPath(projectId, `/sources/${encodeURIComponent(source.id)}`),
    );
  }
  return current;
}

/** An `analyze` run that reads the imported source into its AppModel (P5). */
export function startSourceAnalysis(projectId: string): Promise<Run> {
  return request<Run>("POST", projectPath(projectId, "/analyze"), {
    idempotencyKey: newIdempotencyKey(),
    body: { include_repository: true },
  });
}

export function importGitRepository(
  projectId: string,
  url: string,
  ref: string,
  token: string,
): Promise<Source> {
  return request<Source>("POST", projectPath(projectId, "/repository"), {
    idempotencyKey: newIdempotencyKey(),
    body: {
      url: url.trim(),
      ref: ref.trim() || "main",
      // Used for this clone only and never stored (09 SC-31). Omitted for public repositories.
      ...(token ? { auth: { kind: "token_transient", token } } : {}),
    },
  });
}

export async function uploadRepositoryZip(projectId: string, file: File): Promise<Source> {
  const form = new FormData();
  form.append("file", file, file.name);
  const response = await fetch(absolute(projectPath(projectId, "/repository/upload")), {
    method: "POST",
    body: form,
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      "Idempotency-Key": newIdempotencyKey(),
      ...csrfHeaders("POST"),
    },
  });
  return parseResponse<Source>(response);
}

/** A `modernize` run: it measures the untouched code first, then plans the operations. */
export function startModernize(
  projectId: string,
  operations: ModernizeOperation[],
  scopePaths: string[],
  notes: string | null = null,
): Promise<Run> {
  return request<Run>("POST", projectPath(projectId, "/modernize"), {
    idempotencyKey: newIdempotencyKey(),
    body: {
      operations,
      scope_paths: scopePaths.length > 0 ? scopePaths : null,
      notes: notes?.trim() ? notes.trim() : null,
    },
  });
}

/**
 * A `feature` run on an extend project (17 §5): the server records what the imported code
 * passes first (the baseline), the planner studies the existing code and plans the feature in
 * its architecture and components, and the changed code is held to the baseline.
 */
export function startFeature(
  projectId: string,
  description: string,
  documentIds: string[],
  constraints: string[],
): Promise<Run> {
  return request<Run>("POST", projectPath(projectId, "/features"), {
    idempotencyKey: newIdempotencyKey(),
    body: {
      description: description.trim(),
      document_ids: documentIds.length > 0 ? documentIds : null,
      constraints,
      // Every suite the code has runs and is compared with the baseline; unset, the project
      // decides (an extend project always records one).
      regression: { suites: ["unit"] },
    },
  });
}

/**
 * A new project has no plan yet, so the run needs a prompt or documents to analyze: the
 * description is the prompt and the uploads just accepted are the documents.
 */
export function startExecute(
  projectId: string,
  prompt: string,
  documentIds: string[],
): Promise<Run> {
  return request<Run>("POST", projectPath(projectId, "/execute"), {
    idempotencyKey: newIdempotencyKey(),
    body: {
      plan_run_id: null,
      prompt: prompt.trim() || null,
      document_ids: documentIds.length > 0 ? documentIds : null,
      // The server's AIFP_RUN_MAX_PARALLEL_TASKS sets how many agents work at once.
      options: { skip_plan_approval: false },
      budget_usd: null,
    },
  });
}

/**
 * Before a new application is built, the platform proposes its scope: the product's modules,
 * features and phases, from the description and the documents just uploaded (the analyst waits
 * for them to be read). The person reviews and approves it on the Scope page; the build of
 * phase 1 starts from the approval.
 */
export function proposeScope(
  projectId: string,
): Promise<{ id: string | null; status: string | null }> {
  return request<{ id: string | null; status: string | null }>(
    "POST",
    projectPath(projectId, "/scope/propose"),
  );
}
