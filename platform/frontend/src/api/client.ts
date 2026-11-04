/**
 * Minimal same-origin JSON client. The browser never calls the API on another origin;
 * Vite (dev) and nginx (prod) proxy `/api`, `/healthz` and `/readyz` (09 SC-05).
 */

export class ApiError extends Error {
  readonly status: number | null;
  readonly body: unknown;

  constructor(message: string, status: number | null, body: unknown = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

export interface JsonResponse {
  status: number;
  body: unknown;
}

export async function fetchJson(path: string, signal?: AbortSignal): Promise<JsonResponse> {
  let response: Response;
  try {
    response = await fetch(path, {
      headers: { Accept: "application/json" },
      credentials: "same-origin",
      ...(signal ? { signal } : {}),
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") {
      throw cause;
    }
    const reason = cause instanceof Error ? cause.message : String(cause);
    throw new ApiError(`Network error: ${reason}`, null);
  }

  const text = await response.text();
  if (!text) {
    return { status: response.status, body: null };
  }
  try {
    return { status: response.status, body: JSON.parse(text) as unknown };
  } catch {
    throw new ApiError(
      `Invalid JSON from ${path} (HTTP ${String(response.status)})`,
      response.status,
    );
  }
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
