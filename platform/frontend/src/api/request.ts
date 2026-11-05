/**
 * Same-origin JSON requests for endpoints that are specified (13 §2) but not yet in the generated
 * schema. Same guarantees as `http.ts`: cookies only, CSRF on unsafe methods, RFC 9457 problems
 * become {@link ApiProblem}. Starting runs sends an `Idempotency-Key` (13 §1.7).
 */
import { ApiProblem, csrfHeaders, parseResponse } from "@/api/http";

export type QueryValue = string | number | boolean | null | undefined;

export interface RequestOptions {
  query?: Record<string, QueryValue>;
  body?: unknown;
  signal?: AbortSignal | undefined;
  /** Send an `Idempotency-Key` so a retried click cannot start a second run. */
  idempotencyKey?: string;
}

export function buildPath(path: string, query?: Record<string, QueryValue>): string {
  if (!query) return path;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === null || value === undefined || value === "") continue;
    params.set(key, String(value));
  }
  const text = params.toString();
  return text ? `${path}?${text}` : path;
}

/** Absolute same-origin URL (relative URLs are rejected by `Request` outside the browser). */
export function absolute(path: string): string {
  return typeof window === "undefined" ? path : new URL(path, window.location.origin).toString();
}

export function newIdempotencyKey(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${String(Date.now())}-${Math.random().toString(16).slice(2)}`;
}

export async function request<T>(
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", ...csrfHeaders(method) };
  let body: string | undefined;
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }
  if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey;
  let response: Response;
  try {
    response = await fetch(absolute(buildPath(path, options.query)), {
      method,
      headers,
      credentials: "same-origin",
      ...(body === undefined ? {} : { body }),
      ...(options.signal ? { signal: options.signal } : {}),
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    const reason = cause instanceof Error ? cause.message : String(cause);
    throw new ApiProblem(0, null, `Network error: ${reason}`);
  }
  if (response.status === 204) return null as T;
  return parseResponse<T>(response);
}

/** Encode one path segment (ids are UUIDs, but never trust that in a URL). */
export function seg(value: string): string {
  return encodeURIComponent(value);
}

export function projectPath(projectId: string, rest = ""): string {
  return `/api/v1/projects/${seg(projectId)}${rest}`;
}
