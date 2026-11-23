/**
 * The preview gateway (ADR-006, 08 Part D, 09 SC-35/SC-36).
 *
 * A preview is reached on its own host, `<preview id>[--<service>].<preview domain>`:
 *
 * 1. `GET /__aifp/auth?t=<token>[&next=<path>]` exchanges a signed, single-use token for the
 *    `aifp_pv` cookie on that host and redirects to `/` (or to `next`, a path on the same host,
 *    e.g. a backend's API docs), so the token leaves the URL.
 * 2. Every other request needs that cookie. The gateway looks the preview's route up, sends the
 *    request to the service behind it, and passes the answer back.
 *
 * What it changes on the way (SC-36): the `aifp_pv` cookie never reaches the application; the
 * application's cookies lose any `Domain` and may not be named `aifp_*`; the response gets
 * `Content-Security-Policy: frame-ancestors <app>` and `X-Robots-Tag`. Framing is the gateway's
 * alone: the application's `X-Frame-Options` and its CSP's `frame-ancestors` are dropped (its
 * other directives stay), or a production-ready application could not be previewed at all. It
 * adds no identity.
 *
 * Sessions and used tokens are in this process's memory: a restart, or a second gateway
 * instance, asks the browser to open the preview again.
 */
import { randomBytes, type KeyObject } from "node:crypto";
import http from "node:http";
import net from "node:net";
import type { Duplex } from "node:stream";

import { log } from "./log.js";
import type { PreviewRoute, RouteSource, Upstream } from "./routes.js";
import { UsedTokens, verifyToken } from "./token.js";

export const SERVICE_NAME = "preview-gateway";
export const COOKIE = "aifp_pv";
/** How long a cookie lasts: the preview idle timeout (08 §D2). */
export const SESSION_TTL_S = 30 * 60;
export const MAX_BODY_BYTES = 25 * 1024 * 1024;

const PROBLEM_MEDIA_TYPE = "application/problem+json";
const AUTH_PATH = "/__aifp/auth";
const HOST_LABEL = /^([a-z2-7]{26})(?:--(backend|frontend))?$/;
/** Hop-by-hop headers: about one connection, never forwarded. */
const HOP_BY_HOP = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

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
  const payload = typeof body === "string" ? body : JSON.stringify(body);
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

/** A plain page for a person: the gateway has no application to show. */
function sendPage(res: http.ServerResponse, status: number, title: string, text: string): void {
  const page =
    `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${title}</title>` +
    `<meta name="robots" content="noindex"></head><body style="font-family:system-ui;` +
    `max-width:40rem;margin:4rem auto;padding:0 1rem"><h1 style="font-size:1.25rem">${title}` +
    `</h1><p>${text}</p></body></html>`;
  send(res, status, "text/html", page, { "X-Robots-Tag": "noindex, nofollow" });
}

export interface PreviewOptions {
  /** The preview domain with its port, as in `AIFP_PREVIEW_DOMAIN`. */
  domain: string;
  /** The workspace's origin, the only page allowed to frame a preview. */
  appBaseUrl: string | undefined;
  routes: RouteSource;
  verifyKeys: readonly KeyObject[];
  now?: () => number;
}

export interface ServerOptions {
  version: string;
  /** Absent: the gateway answers health checks only. */
  preview?: PreviewOptions;
}

interface Session {
  previewId: string;
  tokenHash: string;
  untilMs: number;
}

interface Target {
  previewId: string;
  service: string | null;
}

function targetOf(hostHeader: string | undefined, domain: string): Target | null {
  const host = (hostHeader ?? "").toLowerCase();
  const suffix = `.${domain.toLowerCase()}`;
  // The port is part of the configured domain in development; compare with and without it.
  const bare = suffix.replace(/:\d+$/, "");
  const name = host.endsWith(suffix)
    ? host.slice(0, -suffix.length)
    : host.replace(/:\d+$/, "").endsWith(bare)
      ? host.replace(/:\d+$/, "").slice(0, -bare.length)
      : null;
  const match = name === null ? null : HOST_LABEL.exec(name);
  return match?.[1] ? { previewId: match[1], service: match[2] ?? null } : null;
}

/**
 * Where the exchange redirects: `next` when it is a plain path on this host (`/docs`, `/a?b=c`),
 * else `/`. A scheme, `//host`, a backslash or a control character could leave the preview's
 * host, so they are refused.
 */
export function landingPath(next: string | null): string {
  if (next === null || next.length > 512 || !next.startsWith("/") || next.startsWith("//")) {
    return "/";
  }
  for (const char of next) {
    const code = char.charCodeAt(0);
    if (char === "\\" || code < 0x20 || code === 0x7f) return "/";
  }
  return next;
}

function cookieOf(header: string | undefined, name: string): string | null {
  for (const part of (header ?? "").split(";")) {
    const [key, ...rest] = part.trim().split("=");
    if (key === name) return rest.join("=");
  }
  return null;
}

/** The request's cookies without the gateway's own: the application never sees it. */
function withoutGatewayCookie(header: string | undefined): string | null {
  const kept = (header ?? "")
    .split(";")
    .map((part) => part.trim())
    .filter((part) => part !== "" && !part.toLowerCase().startsWith("aifp_"));
  return kept.length > 0 ? kept.join("; ") : null;
}

/** The application's cookies: host-only, and never one of the gateway's names (SC-36). */
function cleanSetCookie(values: string[] | undefined): string[] {
  return (values ?? [])
    .filter((value) => !value.trimStart().toLowerCase().startsWith("aifp_"))
    .map((value) =>
      value
        .split(";")
        .filter((attribute) => !attribute.trim().toLowerCase().startsWith("domain="))
        .join(";"),
    );
}

/**
 * The application's Content-Security-Policy without its `frame-ancestors` directives: every
 * other directive of every policy stays. A header may hold several policies joined by commas,
 * each a `;`-separated list of directives. Undefined when nothing is left.
 */
export function withoutFrameAncestors(value: string | string[] | undefined): string | undefined {
  if (value === undefined) return undefined;
  const policies = (Array.isArray(value) ? value.join(",") : value)
    .split(",")
    .map((policy) =>
      policy
        .split(";")
        .map((directive) => directive.trim())
        .filter(
          (directive) =>
            directive !== "" && directive.split(/\s+/)[0]?.toLowerCase() !== "frame-ancestors",
        )
        .join("; "),
    )
    .filter((policy) => policy !== "");
  return policies.length > 0 ? policies.join(", ") : undefined;
}

function pick(route: PreviewRoute, target: Target, path: string): Upstream | null {
  if (target.service !== null) return route.services.get(target.service) ?? null;
  return route.routes.find((r) => path.startsWith(r.pathPrefix))?.upstream ?? null;
}

class Gateway {
  private readonly sessions = new Map<string, Session>();
  private readonly used = new UsedTokens();
  private readonly now: () => number;

  constructor(private readonly options: PreviewOptions) {
    this.now = options.now ?? Date.now;
  }

  /** The session of this request's cookie, when it is for this preview and still current. */
  private session(req: http.IncomingMessage, target: Target, route: PreviewRoute): boolean {
    const id = cookieOf(req.headers.cookie, COOKIE);
    const found = id === null ? undefined : this.sessions.get(id);
    if (found === undefined) return false;
    if (found.untilMs <= this.now()) {
      this.sessions.delete(id ?? "");
      return false;
    }
    // A restart rotates the preview's token hash: cookies issued before it stop working.
    return found.previewId === target.previewId && found.tokenHash === route.tokenHash;
  }

  private async route(target: Target): Promise<PreviewRoute | null | "unavailable"> {
    try {
      return await this.options.routes.lookup(target.previewId);
    } catch (error) {
      log("error", "routes.lookup_failed", { message: String(error) });
      return "unavailable";
    }
  }

  async handle(req: http.IncomingMessage, res: http.ServerResponse, target: Target): Promise<void> {
    const url = new URL(req.url ?? "/", "http://preview.invalid");
    const route = await this.route(target);
    if (route === "unavailable") {
      sendPage(res, 503, "Preview unavailable", "The preview cannot be reached right now.");
      return;
    }
    if (route === null) {
      sendPage(res, 404, "No such preview", "This preview has stopped or never existed.");
      return;
    }
    if (url.pathname === AUTH_PATH) {
      this.exchange(req, res, target, route, url);
      return;
    }
    if (!this.session(req, target, route)) {
      sendPage(
        res,
        401,
        "Open this preview from the workspace",
        "This address needs a link from the project's Preview page.",
      );
      return;
    }
    const upstream = pick(route, target, url.pathname);
    if (route.status !== "ready" || upstream === null) {
      if (req.method !== "GET" && req.method !== "HEAD") {
        sendProblem(res, {
          code: "preview_not_running",
          title: "The preview is not running",
          status: 503,
          instance: url.pathname,
        });
        return;
      }
      const starting = route.status === "starting";
      sendPage(
        res,
        503,
        starting ? "The preview is starting" : "The preview is not running",
        starting ? "Reload in a moment." : "Start it again from the project's Preview page.",
      );
      return;
    }
    this.proxy(req, res, target, upstream);
  }

  private exchange(
    req: http.IncomingMessage,
    res: http.ServerResponse,
    target: Target,
    route: PreviewRoute,
    url: URL,
  ): void {
    if (req.method !== "GET") {
      sendProblem(
        res,
        {
          code: "method_not_allowed",
          title: "Method not allowed",
          status: 405,
          instance: AUTH_PATH,
        },
        { Allow: "GET" },
      );
      return;
    }
    const nowMs = this.now();
    const result = verifyToken(
      url.searchParams.get("t") ?? "",
      this.options.verifyKeys,
      target.previewId,
      this.used,
      Math.floor(nowMs / 1000),
    );
    if (typeof result === "string") {
      log("warn", "token.rejected", { reason: result, preview: target.previewId });
      sendPage(
        res,
        401,
        "This preview link cannot be used",
        "It has expired or was already used. Open the preview again from the workspace.",
      );
      return;
    }
    for (const [id, session] of this.sessions) {
      if (session.untilMs <= nowMs) this.sessions.delete(id);
    }
    const id = randomBytes(32).toString("base64url");
    this.sessions.set(id, {
      previewId: target.previewId,
      tokenHash: route.tokenHash,
      untilMs: nowMs + SESSION_TTL_S * 1000,
    });
    // Host-only (no Domain), partitioned so it works inside the workspace's iframe (08 §D4).
    const cookie =
      `${COOKIE}=${id}; Path=/; Max-Age=${String(SESSION_TTL_S)}; HttpOnly; Secure; ` +
      "SameSite=None; Partitioned";
    res.writeHead(302, {
      Location: landingPath(url.searchParams.get("next")),
      "Set-Cookie": cookie,
      "Cache-Control": "no-store",
      "Referrer-Policy": "no-referrer",
      "Content-Length": "0",
    });
    res.end();
  }

  private upstreamHeaders(req: http.IncomingMessage, upstream: Upstream): http.OutgoingHttpHeaders {
    const headers: http.OutgoingHttpHeaders = {};
    for (const [name, value] of Object.entries(req.headers)) {
      if (value === undefined || HOP_BY_HOP.has(name) || name === "cookie" || name === "host") {
        continue;
      }
      if (name.startsWith("x-forwarded-") || name.startsWith("x-aifp-")) continue;
      headers[name] = value;
    }
    const cookies = withoutGatewayCookie(req.headers.cookie);
    if (cookies !== null) headers.cookie = cookies;
    // The application is told it is reached as localhost: dev servers (Vite, Next.js) refuse
    // host names they do not know, and the upstream may be a container name.
    headers.host = `localhost:${String(upstream.port)}`;
    headers["x-forwarded-host"] = req.headers.host ?? "";
    headers["x-forwarded-proto"] = "encrypted" in req.socket ? "https" : "http";
    headers["x-forwarded-for"] = req.socket.remoteAddress ?? "";
    return headers;
  }

  private proxy(
    req: http.IncomingMessage,
    res: http.ServerResponse,
    target: Target,
    upstream: Upstream,
  ): void {
    const declared = Number(req.headers["content-length"] ?? 0);
    if (declared > MAX_BODY_BYTES) {
      sendProblem(res, {
        code: "payload_too_large",
        title: "The request body is too large",
        status: 413,
        instance: req.url ?? "/",
      });
      return;
    }
    const outgoing = http.request({
      host: upstream.host,
      port: upstream.port,
      method: req.method,
      path: req.url,
      headers: this.upstreamHeaders(req, upstream),
    });
    let received = 0;
    req.on("data", (chunk: Buffer) => {
      received += chunk.length;
      if (received > MAX_BODY_BYTES) {
        outgoing.destroy();
        req.destroy();
      }
    });
    outgoing.on("response", (answer) => {
      const headers: http.OutgoingHttpHeaders = {};
      for (const [name, value] of Object.entries(answer.headers)) {
        if (value === undefined || HOP_BY_HOP.has(name) || name === "set-cookie") continue;
        // Framing is the gateway's (below): an application that forbids every frame, as a
        // production-ready one does, could not be shown in the workspace's preview at all.
        if (name === "x-frame-options") continue;
        headers[name] = value;
      }
      const cookies = cleanSetCookie(answer.headers["set-cookie"]);
      if (cookies.length > 0) headers["set-cookie"] = cookies;
      // A redirect to the service's own address is a redirect within the preview.
      const location = answer.headers.location;
      const own = [upstream.host, "localhost", "127.0.0.1"]
        .map((host) => `http://${host}:${String(upstream.port)}`)
        .find((origin) => typeof location === "string" && location.startsWith(origin));
      if (typeof location === "string" && own !== undefined) {
        headers.location = location.slice(own.length) || "/";
      }
      // SC-36: the two response headers the gateway always adds. An application's own CSP stays
      // (policies combine restrictively), all but its frame-ancestors: who may frame a preview
      // is the gateway's to say, the workspace only. A migrated application's production
      // headers (frame-ancestors 'none', X-Frame-Options DENY) blanked its live preview.
      const policy = `frame-ancestors ${this.options.appBaseUrl ?? "'none'"}`;
      // Node joins repeated Content-Security-Policy headers with a comma; adding ours the same
      // way keeps every policy in force.
      const existing = withoutFrameAncestors(answer.headers["content-security-policy"]);
      headers["content-security-policy"] =
        existing === undefined ? policy : `${existing}, ${policy}`;
      headers["x-robots-tag"] = "noindex, nofollow";
      res.writeHead(answer.statusCode ?? 502, headers);
      answer.pipe(res);
    });
    outgoing.on("error", (error) => {
      // The service went away: the cached route may be stale.
      this.options.routes.forget(target.previewId);
      log("warn", "upstream.failed", { preview: target.previewId, message: error.message });
      if (!res.headersSent) {
        sendPage(res, 502, "The preview did not answer", "The application may have stopped.");
      } else {
        res.destroy();
      }
    });
    req.pipe(outgoing);
  }

  /** WebSocket and other upgrades (hot reload): the same checks, then bytes both ways. */
  async upgrade(req: http.IncomingMessage, socket: Duplex, head: Buffer): Promise<void> {
    const target = targetOf(req.headers.host, this.options.domain);
    const refuse = (status: string) => {
      socket.end(`HTTP/1.1 ${status}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n`);
    };
    if (target === null) {
      refuse("404 Not Found");
      return;
    }
    const route = await this.route(target);
    if (route === null || route === "unavailable" || !this.session(req, target, route)) {
      refuse("401 Unauthorized");
      return;
    }
    const upstream = pick(route, target, new URL(req.url ?? "/", "http://x.invalid").pathname);
    if (route.status !== "ready" || upstream === null) {
      refuse("503 Service Unavailable");
      return;
    }
    const peer = net.connect(upstream.port, upstream.host, () => {
      const headers = this.upstreamHeaders(req, upstream);
      headers.connection = "Upgrade";
      headers.upgrade = req.headers.upgrade ?? "websocket";
      const lines = [`${req.method ?? "GET"} ${req.url ?? "/"} HTTP/1.1`];
      for (const [name, value] of Object.entries(headers)) {
        for (const item of [value].flat()) {
          if (item !== undefined) lines.push(`${name}: ${String(item)}`);
        }
      }
      peer.write(`${lines.join("\r\n")}\r\n\r\n`);
      if (head.length > 0) peer.write(head);
      peer.pipe(socket);
      socket.pipe(peer);
    });
    peer.on("error", () => {
      refuse("502 Bad Gateway");
    });
    socket.on("error", () => {
      peer.destroy();
    });
    // When either side goes away, so does the other: no half-open connection is kept.
    socket.on("close", () => {
      peer.destroy();
    });
    peer.on("close", () => {
      socket.destroy();
    });
  }
}

export function createServer({ version, preview }: ServerOptions): http.Server {
  const gateway = preview === undefined ? null : new Gateway(preview);
  const server = http.createServer((req, res) => {
    const path = new URL(req.url ?? "/", "http://gateway.invalid").pathname;
    const target = preview === undefined ? null : targetOf(req.headers.host, preview.domain);

    if (target !== null && gateway !== null) {
      gateway.handle(req, res, target).catch((error: unknown) => {
        log("error", "request.failed", { message: String(error) });
        if (!res.headersSent) sendPage(res, 500, "Preview error", "The request failed.");
        else res.destroy();
      });
      return;
    }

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

    if (gateway === null) {
      sendProblem(res, {
        code: "not_implemented",
        title: "Preview routing is not configured",
        status: 501,
        instance: path,
      });
      return;
    }
    sendProblem(res, {
      code: "not_found",
      title: "Not a preview address",
      status: 404,
      instance: path,
    });
  });
  if (gateway !== null) {
    server.on("upgrade", (req, socket, head) => {
      gateway.upgrade(req, socket, head).catch(() => {
        socket.destroy();
      });
    });
  }
  return server;
}
