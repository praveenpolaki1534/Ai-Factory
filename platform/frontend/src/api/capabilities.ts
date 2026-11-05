/**
 * Which API endpoints the running backend actually serves.
 *
 * The UI is built against the full specification (13) while the backend lands endpoint by
 * endpoint. Instead of guessing, the browser reads the live OpenAPI document
 * (`GET /api/v1/openapi.json`) and each feature asks for the operation it needs. A missing
 * operation renders as "waiting on backend" with the exact endpoint (FR-UI-12: unavailable
 * features are disabled with a reason, never simulated). When the endpoint ships, the feature
 * turns on without a frontend change.
 */
import { useQuery } from "@tanstack/react-query";

import { isRecord } from "@/api/client";
import { absolute } from "@/api/request";

export type Operation = `${"GET" | "POST" | "PUT" | "PATCH" | "DELETE"} /api/v1/${string}`;

/**
 * `loading`: the catalog has not answered yet (wait). `unknown`: it could not be read (for example
 * it is disabled in this deployment); callers then try the request and show its real outcome.
 */
export type Availability = "available" | "missing" | "unknown" | "loading";

export interface ApiCatalog {
  version: string | null;
  operations: ReadonlySet<string>;
}

const CATALOG_PATH = "/api/v1/openapi.json";
const METHODS = ["get", "post", "put", "patch", "delete"] as const;

/** Path templates are compared with parameter names erased: `/projects/{id}` = `/projects/{x}`. */
export function normalizeTemplate(path: string): string {
  return path.replace(/\{[^}]+\}/g, "{}");
}

export function operationKey(method: string, path: string): string {
  return `${method.toUpperCase()} ${normalizeTemplate(path)}`;
}

export function parseCatalog(document: unknown): ApiCatalog {
  const operations = new Set<string>();
  let version: string | null = null;
  if (isRecord(document)) {
    if (isRecord(document.info) && typeof document.info.version === "string") {
      version = document.info.version;
    }
    if (isRecord(document.paths)) {
      for (const [path, item] of Object.entries(document.paths)) {
        if (!isRecord(item)) continue;
        for (const method of METHODS) {
          if (method in item) operations.add(operationKey(method, path));
        }
      }
    }
  }
  return { version, operations };
}

async function fetchCatalog(signal: AbortSignal): Promise<ApiCatalog> {
  const response = await fetch(absolute(CATALOG_PATH), {
    headers: { Accept: "application/json" },
    credentials: "same-origin",
    signal,
  });
  if (!response.ok)
    throw new Error(`OpenAPI document unavailable (HTTP ${String(response.status)})`);
  return parseCatalog(await response.json());
}

export const CATALOG_KEY = ["api-catalog"] as const;

export function useApiCatalog() {
  return useQuery({
    queryKey: CATALOG_KEY,
    queryFn: ({ signal }) => fetchCatalog(signal),
    staleTime: 60_000,
    // Endpoints appear while the backend is developed; re-read every two minutes.
    refetchInterval: 120_000,
    retry: 1,
  });
}

export function availabilityOf(
  catalog: ApiCatalog | undefined,
  operation: Operation,
  loading = false,
): Availability {
  if (!catalog) return loading ? "loading" : "unknown";
  const [method = "GET", path = ""] = operation.split(" ");
  return catalog.operations.has(operationKey(method, path)) ? "available" : "missing";
}

/**
 * Only a catalog that positively lacks the operation disables a feature; an unreadable catalog
 * (`unknown`) means "try it", so the request itself reports the real outcome.
 */
export function useEndpoint(operation: Operation): Availability {
  const catalog = useApiCatalog();
  return availabilityOf(catalog.data, operation, catalog.isPending);
}

export function useEndpoints<K extends string>(
  operations: Record<K, Operation>,
): Record<K, Availability> {
  const catalog = useApiCatalog();
  const result = {} as Record<K, Availability>;
  for (const key of Object.keys(operations) as K[]) {
    result[key] = availabilityOf(catalog.data, operations[key], catalog.isPending);
  }
  return result;
}

export function canTry(availability: Availability): boolean {
  return availability === "available" || availability === "unknown";
}
