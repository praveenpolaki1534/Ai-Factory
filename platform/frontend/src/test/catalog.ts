/**
 * Stub for the live OpenAPI document that feature gates read (`src/api/capabilities.ts`).
 *
 * ```ts
 * stubApi({ ...catalogRoute(["GET /api/v1/projects/{project_id}/files"]), ... })
 * ```
 * Operations not listed are reported as "not served yet", so a test can cover both states.
 */
export function catalogDocument(operations: readonly string[]) {
  const paths: Record<string, Record<string, object>> = {};
  for (const operation of operations) {
    const [method = "GET", path = ""] = operation.split(" ");
    paths[path] ??= {};
    const item = paths[path];
    item[method.toLowerCase()] = { responses: {} };
  }
  return { openapi: "3.1.0", info: { title: "aifp", version: "test" }, paths };
}

export function catalogRoute(operations: readonly string[]) {
  return { "GET /api/v1/openapi.json": { status: 200, body: catalogDocument(operations) } };
}
