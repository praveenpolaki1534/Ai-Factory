import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RELEASE_REPORT_OP, verdictTone } from "@/features/delivery/release-report";
import { ReleaseReport } from "@/features/delivery/ReleaseReport";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000007";
const URL = `GET /api/v1/projects/${PROJECT}/release-report`;

function renderReport() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ReleaseReport projectId={PROJECT} />
    </QueryClientProvider>,
  );
}

describe("release report on the delivery page", () => {
  it("shows the verdict and the report the evidence supports", async () => {
    stubApi({
      ...catalogRoute([RELEASE_REPORT_OP]),
      [URL]: {
        status: 200,
        body: {
          status: "available",
          commit_sha: "c1",
          version_no: 4,
          verdict: "Ready with open items",
          markdown: "# Release report\n\n2 of 3 stories verified in a browser.",
        },
      },
    });
    renderReport();
    expect(await screen.findByText("Ready with open items")).toBeInTheDocument();
    expect(screen.getByText("2 of 3 stories verified in a browser.")).toBeInTheDocument();
  });

  it("says why when the version has no report", async () => {
    stubApi({
      ...catalogRoute([RELEASE_REPORT_OP]),
      [URL]: {
        status: 200,
        body: { status: "unavailable", reason: "No release report was recorded for this version" },
      },
    });
    renderReport();
    expect(
      await screen.findByText("No release report was recorded for this version"),
    ).toBeInTheDocument();
  });

  it("waits for the backend when the route is not served", async () => {
    stubApi({ ...catalogRoute([]) });
    renderReport();
    expect(await screen.findByText(/The release report arrives in/)).toBeInTheDocument();
  });

  it("colours only a clean verdict as ready", () => {
    expect(verdictTone("Ready")).toBe("ok");
    expect(verdictTone("Ready with open items")).toBe("warn");
    expect(verdictTone("Not ready")).toBe("fail");
    expect(verdictTone(null)).toBe("warn");
  });
});
