import { vi } from "vitest";

export interface Recorded {
  method: string;
  path: string;
  /** Query string with its leading "?", or "". */
  search: string;
  headers: Headers;
  body: string;
}

type Reply =
  { status: number; body?: unknown } | ((request: Recorded) => { status: number; body?: unknown });

/**
 * Stub `fetch` with routes keyed by "METHOD /path" (query string ignored) and record every request.
 * Unknown routes fail the request loudly, so a screen can never pass on data it did not ask for.
 */
export function stubApi(routes: Record<string, Reply>) {
  const requests: Recorded[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(String(input), init);
    const url = new URL(request.url, window.location.origin);
    const recorded: Recorded = {
      method: request.method,
      path: url.pathname,
      search: url.search,
      headers: request.headers,
      body: request.method === "GET" ? "" : await request.clone().text(),
    };
    requests.push(recorded);
    const route = routes[`${request.method} ${url.pathname}`];
    if (route === undefined) {
      throw new Error(`unexpected request ${request.method} ${url.pathname}`);
    }
    const reply = typeof route === "function" ? route(recorded) : route;
    const headers = { "Content-Type": "application/json" };
    if (reply.status === 204) return new Response(null, { status: 204 });
    return new Response(JSON.stringify(reply.body ?? null), { status: reply.status, headers });
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

export function problem(status: number, code: string, title: string, detail: string | null = null) {
  return {
    status,
    body: {
      type: `urn:aifp:error:${code}`,
      title,
      status,
      detail,
      instance: null,
      code,
      request_id: "req_test",
      errors: null,
      context: null,
    },
  };
}
