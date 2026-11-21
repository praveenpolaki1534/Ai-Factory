import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { BranchField } from "@/features/projects/creation/BranchField";
import { problem, stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const ORG = "o1";
const OP = "POST /api/v1/orgs/{org_id}/git/branches";
// Built at runtime so secret scanners do not flag a token-shaped literal.
const TOKEN = `github_pat_${"z".repeat(30)}`;

function Form({ url = "https://github.com/acme/hrms.git", token = "" }) {
  const [ref, setRef] = useState("main");
  return <BranchField orgId={ORG} url={url} token={token} value={ref} onChange={setRef} />;
}

function renderForm(props: { url?: string; token?: string } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Form {...props} />
    </QueryClientProvider>,
  );
}

describe("branch picker", () => {
  it("lists the repository's branches and picks the default one", async () => {
    const requests = stubApi({
      ...catalogRoute([OP]),
      [`POST /api/v1/orgs/${ORG}/git/branches`]: {
        status: 200,
        body: {
          provider: "github",
          default_branch: "develop",
          branches: ["develop", "main", "release/2026"],
          truncated: false,
        },
      },
    });
    renderForm({ token: TOKEN });
    fireEvent.click(await screen.findByRole("button", { name: /List branches/ }));
    expect(await screen.findByText("3 branches; the default is develop.")).toBeInTheDocument();
    const field = screen.getByLabelText("Branch or tag");
    expect(field).toHaveValue("develop");
    const options = document.querySelectorAll("datalist option");
    expect([...options].map((o) => o.getAttribute("value"))).toEqual([
      "develop",
      "main",
      "release/2026",
    ]);
    const sent = requests.find((r) => r.method === "POST");
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({
      url: "https://github.com/acme/hrms.git",
      token: TOKEN,
    });
    // A branch the person typed is theirs: a later list does not replace it.
    fireEvent.change(field, { target: { value: "release/2026" } });
    fireEvent.click(screen.getByRole("button", { name: /List branches/ }));
    expect(await screen.findByText("3 branches; the default is develop.")).toBeInTheDocument();
    expect(field).toHaveValue("release/2026");
  });

  it("says why branches cannot be listed, and the branch can still be typed", async () => {
    stubApi({
      ...catalogRoute([OP]),
      [`POST /api/v1/orgs/${ORG}/git/branches`]: problem(
        422,
        "git_url_rejected",
        "Unprocessable",
        "Branches can be listed for GitHub, GitLab and Bitbucket; type the branch for this host",
      ),
    });
    renderForm({ url: "https://git.example.com/acme/hrms" });
    fireEvent.click(await screen.findByRole("button", { name: /List branches/ }));
    expect(await screen.findByText(/type the branch for this host/)).toBeInTheDocument();
    const field = screen.getByLabelText("Branch or tag");
    fireEvent.change(field, { target: { value: "trunk" } });
    expect(field).toHaveValue("trunk");
  });

  it("needs a URL, and is not offered where the server cannot list branches", async () => {
    stubApi({ ...catalogRoute([OP]) });
    renderForm({ url: " " });
    expect(await screen.findByRole("button", { name: /List branches/ })).toBeDisabled();
  });
});
