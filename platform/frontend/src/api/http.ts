/**
 * Typed same-origin client for /api/v1, generated types from `schema.gen.ts` (openapi-typescript).
 *
 * - Cookies carry the session (`credentials: "same-origin"`); the browser never talks to another
 *   origin (09 SC-05).
 * - Unsafe methods send `X-CSRF-Token`, copied from the readable CSRF cookie (09 SC-04).
 * - Non-2xx responses become {@link ApiProblem} with the RFC 9457 body (13 §1.5), so screens can
 *   show `title`/`detail` and field errors instead of guessing.
 */
import createClient, { type Middleware } from "openapi-fetch";

import type { components, paths } from "@/api/schema.gen";

export type Schemas = components["schemas"];

const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
// `__Host-` prefixed when cookies are Secure; unprefixed on plain-http local/ci (backend deps.py).
const CSRF_COOKIES = ["__Host-aifp_csrf", "aifp_csrf"];

export function readCsrfCookie(cookies: string = document.cookie): string | null {
  for (const part of cookies.split(";")) {
    const separator = part.indexOf("=");
    if (separator < 0) continue;
    const name = part.slice(0, separator).trim();
    if (CSRF_COOKIES.includes(name)) {
      return decodeURIComponent(part.slice(separator + 1).trim());
    }
  }
  return null;
}

export function csrfHeaders(method: string): Record<string, string> {
  if (!UNSAFE_METHODS.has(method.toUpperCase())) return {};
  const token = readCsrfCookie();
  return token ? { "X-CSRF-Token": token } : {};
}

export interface FieldProblem {
  loc: (string | number)[];
  msg: string;
  type: string;
}

export interface ProblemDetails {
  code: string;
  title: string;
  status: number;
  detail: string | null;
  errors: FieldProblem[] | null;
  context: Record<string, unknown> | null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function toProblem(body: unknown): ProblemDetails | null {
  if (!isRecord(body) || typeof body.code !== "string" || typeof body.title !== "string") {
    return null;
  }
  return {
    code: body.code,
    title: body.title,
    status: typeof body.status === "number" ? body.status : 0,
    detail: typeof body.detail === "string" ? body.detail : null,
    errors: Array.isArray(body.errors) ? (body.errors as FieldProblem[]) : null,
    context: isRecord(body.context) ? body.context : null,
  };
}

/** A failed API call. `status` is 0 when the request never got an HTTP response. */
export class ApiProblem extends Error {
  readonly status: number;
  readonly problem: ProblemDetails | null;

  constructor(status: number, problem: ProblemDetails | null, message?: string) {
    super(
      message ?? problem?.detail ?? problem?.title ?? `Request failed (HTTP ${String(status)})`,
    );
    this.name = "ApiProblem";
    this.status = status;
    this.problem = problem;
  }

  get code(): string | null {
    return this.problem?.code ?? null;
  }

  /** Field errors keyed by the last `loc` segment (`["body", "name"]` → `name`). */
  fieldErrors(): Record<string, string> {
    const result: Record<string, string> = {};
    for (const error of this.problem?.errors ?? []) {
      const key = String(error.loc[error.loc.length - 1] ?? "");
      if (key && !(key in result)) result[key] = error.msg;
    }
    return result;
  }
}

const csrf: Middleware = {
  onRequest({ request }) {
    for (const [name, value] of Object.entries(csrfHeaders(request.method))) {
      request.headers.set(name, value);
    }
    return request;
  },
};

export const api = createClient<paths>({
  baseUrl: typeof window === "undefined" ? "" : window.location.origin,
  credentials: "same-origin",
  // Resolved per call (not captured at import), so tests and polyfills can replace fetch.
  fetch: (request: Request) => globalThis.fetch(request),
});
api.use(csrf);

interface ClientResult<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

/** Await an openapi-fetch call; return `data` on 2xx, throw {@link ApiProblem} otherwise. */
export async function call<T>(request: Promise<ClientResult<T>>): Promise<T> {
  let result: ClientResult<T>;
  try {
    result = await request;
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    const reason = cause instanceof Error ? cause.message : String(cause);
    throw new ApiProblem(0, null, `Network error: ${reason}`);
  }
  if (result.response.ok) {
    return result.data as T;
  }
  throw new ApiProblem(result.response.status, toProblem(result.error));
}

/** Parse a raw `fetch` response the same way (multipart uploads bypass openapi-fetch). */
export async function parseResponse<T>(response: Response): Promise<T> {
  const text = await response.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text) as unknown;
    } catch {
      throw new ApiProblem(response.status, null, `Invalid JSON (HTTP ${String(response.status)})`);
    }
  }
  if (!response.ok) throw new ApiProblem(response.status, toProblem(body));
  return body as T;
}

export function isUnauthenticated(error: unknown): boolean {
  return error instanceof ApiProblem && error.status === 401;
}
