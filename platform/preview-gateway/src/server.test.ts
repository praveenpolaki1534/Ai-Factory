import type { AddressInfo } from "node:net";
import type http from "node:http";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { createServer } from "./server.js";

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
      title: "Preview routing is not available yet",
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
