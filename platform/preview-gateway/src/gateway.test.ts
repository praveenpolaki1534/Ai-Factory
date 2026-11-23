/**
 * The gateway end to end, with real HTTP: a route source that checks the gateway's signature, an
 * application behind it, and tokens signed with a key made for the test.
 */
import { createHash, createHmac, generateKeyPairSync, sign as signBytes } from "node:crypto";
import http from "node:http";
import net, { type AddressInfo } from "node:net";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { RouteSource } from "./routes.js";
import { COOKIE, createServer, landingPath } from "./server.js";

const PREVIEW = "abcdefghijklmnopqrstuvwxyz";
const SECRET = "route-lookup-secret-0123456789abcdef";
const DOMAIN = "preview.localhost";
const APP = "http://localhost:5173";
const { publicKey, privateKey } = generateKeyPairSync("ed25519");

function listen(server: http.Server): Promise<number> {
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      resolve((server.address() as AddressInfo).port);
    });
  });
}

function close(server: http.Server): Promise<void> {
  return new Promise((resolve) => {
    server.closeAllConnections();
    server.close(() => {
      resolve();
    });
  });
}

function token(claims: Record<string, unknown> = {}): string {
  const now = Math.floor(Date.now() / 1000);
  const b64 = (value: object) => Buffer.from(JSON.stringify(value)).toString("base64url");
  const head = b64({ alg: "EdDSA", typ: "JWT" });
  const body = b64({
    aud: "preview",
    pid: PREVIEW,
    sub: "user-1",
    iat: now,
    exp: now + 300,
    jti: `jti-${String(Math.random())}`,
    ...claims,
  });
  const signature = signBytes(null, Buffer.from(`${head}.${body}`), privateKey);
  return `${head}.${body}.${signature.toString("base64url")}`;
}

let app: http.Server;
let source: http.Server;
let gateway: http.Server;
let gatewayPort: number;
let route: Record<string, unknown> | null;
let lookups: number;
let seen: http.IncomingMessage["headers"][];

/** A request to the gateway as if it had arrived on the preview's host. */
function ask(
  path: string,
  init: { method?: string; cookie?: string; host?: string; body?: string } = {},
): Promise<Response> {
  const headers: Record<string, string> = { Host: init.host ?? `${PREVIEW}.${DOMAIN}` };
  if (init.cookie !== undefined) headers.Cookie = init.cookie;
  return new Promise((resolve, reject) => {
    const req = http.request(
      { host: "127.0.0.1", port: gatewayPort, path, method: init.method ?? "GET", headers },
      (res) => {
        const chunks: Buffer[] = [];
        res.on("data", (chunk: Buffer) => chunks.push(chunk));
        res.on("end", () => {
          const out = new Headers();
          for (const [name, value] of Object.entries(res.headers)) {
            for (const item of [value].flat()) if (item !== undefined) out.append(name, item);
          }
          const empty = res.statusCode === 302 || res.statusCode === 204;
          resolve(
            new Response(empty ? null : Buffer.concat(chunks), {
              status: res.statusCode ?? 0,
              headers: out,
            }),
          );
        });
      },
    );
    req.on("error", reject);
    req.end(init.body);
  });
}

async function signIn(): Promise<string> {
  const response = await ask(`/__aifp/auth?t=${token()}`);
  expect(response.status).toBe(302);
  const cookie = response.headers.get("set-cookie") ?? "";
  return cookie.split(";")[0] ?? "";
}

beforeEach(async () => {
  seen = [];
  lookups = 0;
  app = http.createServer((req, res) => {
    seen.push(req.headers);
    if (req.url === "/redirect") {
      res.writeHead(302, { Location: `http://${req.headers.host ?? ""}/landed` });
      res.end();
      return;
    }
    res.writeHead(200, {
      "Content-Type": "text/plain",
      // A production-ready application forbids every frame; the workspace must still show it.
      "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
      "X-Frame-Options": "DENY",
      "Set-Cookie": ["session=abc; Domain=example.com; Path=/", "aifp_pv=stolen; Path=/"],
    });
    res.end(`app saw ${req.method ?? ""} ${req.url ?? ""}`);
  });
  app.on("upgrade", (req, socket) => {
    seen.push(req.headers);
    socket.write(
      "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n",
    );
    socket.on("data", (data: Buffer) => socket.write(`echo:${data.toString()}`));
    socket.on("end", () => socket.end());
    socket.on("error", () => socket.destroy());
  });
  const appPort = await listen(app);
  route = {
    status: "ready",
    routes: [
      { path_prefix: "/", service: "backend", upstream_host: "127.0.0.1", upstream_port: appPort },
    ],
    services: [{ name: "backend", host: "127.0.0.1", port: appPort }],
    token_hash: "aa".repeat(32),
    expires_at: new Date(Date.now() + 3_600_000).toISOString(),
  };
  source = http.createServer((req, res) => {
    lookups += 1;
    const h = req.headers;
    const message = [
      String(h["x-aifp-timestamp"]),
      String(h["x-aifp-nonce"]),
      "GET",
      req.url ?? "",
      createHash("sha256").update("").digest("hex"),
    ].join("\n");
    const expected = createHmac("sha256", SECRET).update(message).digest("hex");
    if (h["x-aifp-signature"] !== expected) {
      res.writeHead(401).end();
      return;
    }
    if (route === null || req.url !== `/internal/preview-routes/${PREVIEW}`) {
      res.writeHead(404).end();
      return;
    }
    res.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify(route));
  });
  const sourcePort = await listen(source);
  gateway = createServer({
    version: "test",
    preview: {
      domain: DOMAIN,
      appBaseUrl: APP,
      verifyKeys: [publicKey],
      routes: new RouteSource(
        `http://127.0.0.1:${String(sourcePort)}/internal/preview-routes`,
        SECRET,
      ),
    },
  });
  gatewayPort = await listen(gateway);
});

afterEach(async () => {
  await Promise.all([close(gateway), close(source), close(app)]);
});

describe("preview gateway", () => {
  it("exchanges a token for a host-only cookie, then proxies with it", async () => {
    const refused = await ask("/");
    expect(refused.status).toBe(401);
    expect(seen).toHaveLength(0); // nothing reached the application

    const exchanged = await ask(`/__aifp/auth?t=${token()}`);
    expect(exchanged.status).toBe(302);
    expect(exchanged.headers.get("location")).toBe("/"); // the token leaves the URL
    const setCookie = exchanged.headers.get("set-cookie") ?? "";
    expect(setCookie).toMatch(/^aifp_pv=[\w-]{40,}; Path=\/; Max-Age=1800; HttpOnly; Secure; /);
    expect(setCookie).toContain("SameSite=None; Partitioned");
    expect(setCookie.toLowerCase()).not.toContain("domain=");

    const cookie = setCookie.split(";")[0] ?? "";
    const answer = await ask("/items?page=2", { cookie: `${cookie}; theme=dark` });
    expect(answer.status).toBe(200);
    expect(await answer.text()).toBe("app saw GET /items?page=2");
    // SC-36: the application's own policy stays, the gateway's is added; cookies are cleaned.
    expect(answer.headers.get("content-security-policy")).toBe(
      `default-src 'self', frame-ancestors ${APP}`,
    );
    expect(answer.headers.get("x-frame-options")).toBeNull(); // framing is the gateway's
    expect(answer.headers.get("x-robots-tag")).toBe("noindex, nofollow");
    expect(answer.headers.getSetCookie()).toEqual(["session=abc; Path=/"]);
    // The application sees its own cookies, never the gateway's, and where the request came from.
    const forwarded = seen.at(-1) ?? {};
    expect(forwarded.cookie).toBe("theme=dark");
    expect(forwarded["x-forwarded-host"]).toBe(`${PREVIEW}.${DOMAIN}`);
    expect(forwarded["x-forwarded-proto"]).toBe("http");

    const redirect = await ask("/redirect", { cookie });
    expect(redirect.headers.get("location")).toBe("/landed"); // not the service's own address
  });

  it("lands on the path the link names, never off the preview's host", async () => {
    const docs = await ask(`/__aifp/auth?t=${token()}&next=%2Fdocs`);
    expect(docs.status).toBe(302);
    expect(docs.headers.get("location")).toBe("/docs");
    expect(landingPath("/items?page=2")).toBe("/items?page=2");
    for (const away of [
      null,
      "",
      "docs",
      "//evil.example/x",
      "/\\evil.example",
      "https://evil.example/",
      "/a\nSet-Cookie: x=1",
      `/${"a".repeat(600)}`,
    ]) {
      expect(landingPath(away)).toBe("/");
    }
  });

  it("refuses a used, foreign or forged token", async () => {
    const once = token();
    expect((await ask(`/__aifp/auth?t=${once}`)).status).toBe(302);
    expect((await ask(`/__aifp/auth?t=${once}`)).status).toBe(401);
    const other = token({ pid: "bcdefghijklmnopqrstuvwxyza" });
    expect((await ask(`/__aifp/auth?t=${other}`)).status).toBe(401);
    expect((await ask(`/__aifp/auth?t=${token({ aud: "api" })}`)).status).toBe(401);
    expect((await ask(`/__aifp/auth?t=${token().slice(0, -4)}AAAA`)).status).toBe(401);
    expect((await ask("/__aifp/auth")).status).toBe(401);
    expect((await ask(`/__aifp/auth?t=${token()}`, { method: "POST" })).status).toBe(405);
    expect((await ask("/", { cookie: `${COOKIE}=made-up` })).status).toBe(401);
  });

  it("stops honouring cookies when the preview restarts, and knows a stopped preview", async () => {
    const cookie = await signIn();
    expect((await ask("/", { cookie })).status).toBe(200);
    // A restart rotates the token hash; a new gateway (no cache) sees it at once.
    route = { ...route, token_hash: "bb".repeat(32) };
    await close(gateway);
    const port = (source.address() as AddressInfo).port;
    gateway = createServer({
      version: "test",
      preview: {
        domain: DOMAIN,
        appBaseUrl: APP,
        verifyKeys: [publicKey],
        routes: new RouteSource(`http://127.0.0.1:${String(port)}/internal/preview-routes`, SECRET),
      },
    });
    gatewayPort = await listen(gateway);
    expect((await ask("/", { cookie })).status).toBe(401);
    const fresh = await signIn();
    route = { ...route, status: "starting", routes: [], services: [] };
    await close(gateway);
    gateway = createServer({
      version: "test",
      preview: {
        domain: DOMAIN,
        appBaseUrl: APP,
        verifyKeys: [publicKey],
        routes: new RouteSource(`http://127.0.0.1:${String(port)}/internal/preview-routes`, SECRET),
      },
    });
    gatewayPort = await listen(gateway);
    // Sessions live in the gateway's memory: a new process asks for a new link.
    expect((await ask("/", { cookie: fresh })).status).toBe(401);
    route = null;
    await close(gateway);
    gateway = createServer({
      version: "test",
      preview: {
        domain: DOMAIN,
        appBaseUrl: APP,
        verifyKeys: [publicKey],
        routes: new RouteSource(`http://127.0.0.1:${String(port)}/internal/preview-routes`, SECRET),
      },
    });
    gatewayPort = await listen(gateway);
    expect((await ask("/", { cookie: fresh })).status).toBe(404);
    expect((await ask(`/__aifp/auth?t=${token()}`)).status).toBe(404);
  });

  it("caches a route, serves a service on its own host, and reports a dead application", async () => {
    const cookie = await signIn();
    await ask("/a", { cookie });
    await ask("/b", { cookie });
    expect(lookups).toBe(1); // one lookup for the exchange and both requests

    const host = `${PREVIEW}--backend.${DOMAIN}`;
    const own = await ask(`/__aifp/auth?t=${token()}`, { host });
    const serviceCookie = (own.headers.get("set-cookie") ?? "").split(";")[0] ?? "";
    expect((await ask("/docs", { host, cookie: serviceCookie })).status).toBe(200);
    const absent = `${PREVIEW}--frontend.${DOMAIN}`;
    expect((await ask("/", { host: absent, cookie })).status).toBe(503);

    expect((await ask("/healthz", { host: "gateway.internal" })).status).toBe(200);
    expect((await ask("/", { host: "elsewhere.example" })).status).toBe(404);

    await close(app);
    const dead = await ask("/", { cookie });
    expect(dead.status).toBe(502);
    expect(await dead.text()).toContain("did not answer");
  });

  it("passes a WebSocket upgrade through with the same checks", async () => {
    const cookie = await signIn();
    const open = (withCookie: boolean) =>
      new Promise<string>((resolve) => {
        const socket = net.connect(gatewayPort, "127.0.0.1", () => {
          socket.write(
            `GET /hmr HTTP/1.1\r\nHost: ${PREVIEW}.${DOMAIN}\r\nUpgrade: websocket\r\n` +
              `Connection: Upgrade\r\n${withCookie ? `Cookie: ${cookie}\r\n` : ""}\r\n`,
          );
        });
        let data = "";
        socket.on("data", (chunk: Buffer) => {
          data += chunk.toString();
          if (data.includes("101") && !data.includes("echo:")) socket.write("ping");
          if (data.includes("echo:ping") || data.includes("401")) socket.end();
        });
        socket.on("close", () => {
          resolve(data);
        });
      });
    expect(await open(false)).toContain("401 Unauthorized");
    const upgraded = await open(true);
    expect(upgraded).toContain("101 Switching Protocols");
    expect(upgraded).toContain("echo:ping");
    expect(seen.at(-1)?.cookie).toBeUndefined(); // the gateway's cookie stayed behind
  });
});
