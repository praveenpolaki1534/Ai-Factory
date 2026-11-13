/**
 * Where a preview's requests go (08 §D3). The gateway asks its route source,
 * `GET <routes url>/<preview id>`, signed like the worker's requests to the sandbox-runner
 * (09 SC-18), and caches the answer for 30 seconds. It never reads the platform's database.
 */
import { createHash, createHmac, randomBytes } from "node:crypto";

export interface Upstream {
  host: string;
  port: number;
}

export interface PreviewRoute {
  status: string;
  /** `path_prefix` → upstream, longest prefix first. */
  routes: { pathPrefix: string; upstream: Upstream }[];
  /** A service's own upstream, for the `<preview id>--<service>` host. */
  services: Map<string, Upstream>;
  tokenHash: string;
  expiresAtMs: number;
}

export type Fetch = (url: string, init: { headers: Record<string, string> }) => Promise<Response>;

const CACHE_MS = 30_000;
/** A preview that is not there is asked about again soon: it may just be starting. */
const MISSING_CACHE_MS = 3_000;

export function sign(
  secret: string,
  timestamp: string,
  nonce: string,
  method: string,
  path: string,
  body: Buffer = Buffer.alloc(0),
): string {
  const digest = createHash("sha256").update(body).digest("hex");
  const message = [timestamp, nonce, method.toUpperCase(), path, digest].join("\n");
  return createHmac("sha256", secret).update(message, "utf8").digest("hex");
}

function upstream(host: unknown, port: unknown): Upstream | null {
  return typeof host === "string" && host !== "" && typeof port === "number" && port > 0
    ? { host, port }
    : null;
}

function parse(body: unknown): PreviewRoute | null {
  if (typeof body !== "object" || body === null) return null;
  const data = body as Record<string, unknown>;
  const expires = typeof data.expires_at === "string" ? Date.parse(data.expires_at) : NaN;
  if (typeof data.status !== "string" || typeof data.token_hash !== "string") return null;
  if (Number.isNaN(expires)) return null;
  const routes: PreviewRoute["routes"] = [];
  for (const raw of Array.isArray(data.routes) ? data.routes : []) {
    const item = raw as Record<string, unknown>;
    const target = upstream(item.upstream_host, item.upstream_port);
    if (target !== null && typeof item.path_prefix === "string") {
      routes.push({ pathPrefix: item.path_prefix, upstream: target });
    }
  }
  routes.sort((a, b) => b.pathPrefix.length - a.pathPrefix.length);
  const services = new Map<string, Upstream>();
  for (const raw of Array.isArray(data.services) ? data.services : []) {
    const item = raw as Record<string, unknown>;
    const target = upstream(item.host, item.port);
    if (target !== null && typeof item.name === "string") services.set(item.name, target);
  }
  return {
    status: data.status,
    routes,
    services,
    tokenHash: data.token_hash,
    expiresAtMs: expires,
  };
}

export class RouteSource {
  private readonly cache = new Map<string, { route: PreviewRoute | null; until: number }>();

  constructor(
    private readonly baseUrl: string,
    private readonly secret: string,
    private readonly fetcher: Fetch = (url, init) => fetch(url, init),
    private readonly now: () => number = Date.now,
  ) {}

  /** The preview's route, or null when the source does not know it (stopped, expired, never). */
  async lookup(previewId: string): Promise<PreviewRoute | null> {
    const cached = this.cache.get(previewId);
    if (cached !== undefined && cached.until > this.now()) return cached.route;
    const url = new URL(`${this.baseUrl.replace(/\/$/, "")}/${previewId}`);
    const timestamp = String(Math.floor(this.now() / 1000));
    const nonce = randomBytes(16).toString("hex");
    const response = await this.fetcher(url.toString(), {
      headers: {
        Accept: "application/json",
        "X-AIFP-Key-Id": "gateway",
        "X-AIFP-Timestamp": timestamp,
        "X-AIFP-Nonce": nonce,
        "X-AIFP-Signature": sign(this.secret, timestamp, nonce, "GET", url.pathname + url.search),
      },
    });
    if (response.status === 404) {
      this.cache.set(previewId, { route: null, until: this.now() + MISSING_CACHE_MS });
      return null;
    }
    if (!response.ok) throw new Error(`route source answered ${String(response.status)}`);
    const route = parse(await response.json());
    if (route === null) throw new Error("route source sent an unreadable route");
    const live = route.expiresAtMs > this.now() ? route : null;
    this.cache.set(previewId, { route: live, until: this.now() + CACHE_MS });
    return live;
  }

  /** Forget a preview (its cookies stopped matching, or its upstream is gone). */
  forget(previewId: string): void {
    this.cache.delete(previewId);
  }
}
