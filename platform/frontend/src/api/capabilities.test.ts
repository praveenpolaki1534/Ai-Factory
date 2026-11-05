import { describe, expect, it } from "vitest";

import { availabilityOf, canTry, parseCatalog } from "@/api/capabilities";
import { catalogDocument } from "@/test/catalog";

describe("API capability catalog", () => {
  const catalog = parseCatalog(
    catalogDocument([
      "GET /api/v1/projects/{project_id}/runs",
      "POST /api/v1/projects/{project_id}/runs/{run_id}/pause",
    ]),
  );

  it("matches operations regardless of path parameter names", () => {
    expect(availabilityOf(catalog, "GET /api/v1/projects/{id}/runs")).toBe("available");
    expect(availabilityOf(catalog, "POST /api/v1/projects/{project_id}/runs/{x}/pause")).toBe(
      "available",
    );
    expect(availabilityOf(catalog, "GET /api/v1/projects/{project_id}/agents")).toBe("missing");
  });

  it("waits while loading and tries when the catalog cannot be read", () => {
    expect(availabilityOf(undefined, "GET /api/v1/projects/{project_id}/agents", true)).toBe(
      "loading",
    );
    expect(availabilityOf(undefined, "GET /api/v1/projects/{project_id}/agents")).toBe("unknown");
    expect(canTry("loading")).toBe(false);
    expect(canTry("unknown")).toBe(true);
    expect(canTry("missing")).toBe(false);
  });
});
