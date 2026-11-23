import type { AddressInfo } from "node:net";
import type http from "node:http";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { createServer, withoutFrameAncestors } from "./server.js";

let server: http.Server;
let baseUrl: string;

beforeEach(async () => {
  server = createServer({ version: "9.9.9" });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as AddressInfo;
  baseUrl = `http://127.0.0.1:${String(port)}`;
});

afterEach(async () => {
  await new Promise<void>((resolve, reject) => {
    server.close((error) => {
      if (error) reject(error);
      else resolve();
    });
  });
});

describe("preview-gateway server", () => {
  it("answers liveness", async () => {
    const response = await fetch(`${baseUrl}/healthz`);
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(await response.json()).toEqual({
      status: "ok",
      service: "preview-gateway",
      version: "9.9.9",
    });
  });

  it("rejects other methods on /healthz with 405 and Allow", async () => {
    const response = await fetch(`${baseUrl}/healthz`, { method: "POST" });
    expect(response.status).toBe(405);
    expect(response.headers.get("allow")).toBe("GET, HEAD");
    expect(((await response.json()) as { code: string }).code).toBe("method_not_allowed");
  });

  it("returns an honest 501 problem for preview routes", async () => {
    const response = await fetch(`${baseUrl}/some/app/path?x=1`);
    expect(response.status).toBe(501);
    expect(response.headers.get("content-type")).toBe("application/problem+json; charset=utf-8");
    expect(await response.json()).toEqual({
      type: "urn:aifp:error:not_implemented",
      title: "Preview routing is not configured",
      status: 501,
      detail: null,
      instance: "/some/app/path",
      code: "not_implemented",
      request_id: null,
      errors: null,
      context: null,
    });
  });
});

describe("an application's frame-ancestors", () => {
  it("is dropped from every policy, and every other directive stays", () => {
    expect(withoutFrameAncestors(undefined)).toBeUndefined();
    expect(withoutFrameAncestors("frame-ancestors 'none'")).toBeUndefined();
    expect(withoutFrameAncestors("default-src 'self'; FRAME-ANCESTORS 'none'; img-src data:")).toBe(
      "default-src 'self'; img-src data:",
    );
    // Repeated headers arrive joined with a comma: each policy is cleaned on its own.
    expect(
      withoutFrameAncestors("default-src 'none'; frame-ancestors 'none', frame-ancestors 'self'"),
    ).toBe("default-src 'none'");
    expect(withoutFrameAncestors(["script-src 'self'", "frame-ancestors https://x.test"])).toBe(
      "script-src 'self'",
    );
  });
});
