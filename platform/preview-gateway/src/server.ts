/**
 * HTTP server. In P0 the gateway only answers `/healthz`; everything else is an honest
 * `501 not_implemented` problem (no simulated routing, FR-UI-12). Preview proxying with signed
 * tokens arrives in P4 (E4.7) and P7 (E7.2).
 */
import http from "node:http";

export const SERVICE_NAME = "preview-gateway";

const PROBLEM_MEDIA_TYPE = "application/problem+json";

interface Problem {
  code: string;
  title: string;
  status: number;
  instance: string;
}

function send(
  res: http.ServerResponse,
  status: number,
  contentType: string,
  body: unknown,
  headers: Record<string, string> = {},
): void {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    "Content-Type": `${contentType}; charset=utf-8`,
    "Content-Length": Buffer.byteLength(payload),
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    ...headers,
  });
  res.end(payload);
}

function sendProblem(
  res: http.ServerResponse,
  problem: Problem,
  headers: Record<string, string> = {},
): void {
  // RFC 9457 shape from 13 §1.5: absent optional members are null, never omitted.
  send(
    res,
    problem.status,
    PROBLEM_MEDIA_TYPE,
    {
      type: `urn:aifp:error:${problem.code}`,
      title: problem.title,
      status: problem.status,
      detail: null,
      instance: problem.instance,
      code: problem.code,
      request_id: null,
      errors: null,
      context: null,
    },
    headers,
  );
}

export interface ServerOptions {
  version: string;
}

export function createServer({ version }: ServerOptions): http.Server {
  return http.createServer((req, res) => {
    const path = new URL(req.url ?? "/", "http://gateway.invalid").pathname;

    if (path === "/healthz") {
      if (req.method === "GET" || req.method === "HEAD") {
        send(res, 200, "application/json", { status: "ok", service: SERVICE_NAME, version });
        return;
      }
      sendProblem(
        res,
        { code: "method_not_allowed", title: "Method not allowed", status: 405, instance: path },
        { Allow: "GET, HEAD" },
      );
      return;
    }

    sendProblem(res, {
      code: "not_implemented",
      title: "Preview routing is not available yet",
      status: 501,
      instance: path,
    });
  });
}
