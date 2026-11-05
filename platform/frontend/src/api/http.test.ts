import { afterEach, describe, expect, it } from "vitest";

import { api, ApiProblem, call, readCsrfCookie, toProblem } from "@/api/http";
import { problem, stubApi } from "@/test/api-stub";

afterEach(() => {
  document.cookie = "aifp_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
});

describe("api client", () => {
  it("reads the CSRF cookie in both its secure and local forms", () => {
    expect(readCsrfCookie("a=1; __Host-aifp_csrf=tok%3D1; b=2")).toBe("tok=1");
    expect(readCsrfCookie("aifp_csrf=local-token")).toBe("local-token");
    expect(readCsrfCookie("aifp_session=secret")).toBeNull();
  });

  it("sends the CSRF header on unsafe methods only", async () => {
    document.cookie = "aifp_csrf=csrf-123";
    const requests = stubApi({
      "GET /api/v1/orgs": { status: 200, body: { items: [], next_cursor: null } },
      "POST /api/v1/auth/logout": { status: 204 },
    });
    await call(api.GET("/api/v1/orgs"));
    await call(api.POST("/api/v1/auth/logout"));
    expect(requests.map((r) => [r.method, r.headers.get("X-CSRF-Token")])).toEqual([
      ["GET", null],
      ["POST", "csrf-123"],
    ]);
  });

  it("turns RFC 9457 problems into ApiProblem with field errors", async () => {
    stubApi({
      "POST /api/v1/auth/login": {
        status: 422,
        body: {
          ...problem(422, "validation_failed", "Request validation failed").body,
          errors: [{ loc: ["body", "email"], msg: "Not an email", type: "value_error" }],
        },
      },
    });
    const error = await call(
      api.POST("/api/v1/auth/login", { body: { email: "x", password: "y" } }),
    ).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiProblem);
    const failure = error as ApiProblem;
    expect(failure.status).toBe(422);
    expect(failure.code).toBe("validation_failed");
    expect(failure.fieldErrors()).toEqual({ email: "Not an email" });
  });

  it("reports network failures with status 0, never as success", async () => {
    stubApi({});
    const error = await call(api.GET("/api/v1/orgs")).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiProblem);
    expect((error as ApiProblem).status).toBe(0);
  });

  it("ignores bodies that are not problems", () => {
    expect(toProblem({ hello: "world" })).toBeNull();
    expect(toProblem("text")).toBeNull();
  });
});
