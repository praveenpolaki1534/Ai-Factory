import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { PreviewSession } from "@/api/contract";
import { DemoSignIn } from "@/features/preview/DemoSignIn";

function session(name: string, extra: Partial<PreviewSession> = {}): PreviewSession {
  return {
    id: `p--${name}`,
    service_name: name,
    status: "ready",
    container_port: 8000,
    url: null,
    error: null,
    sign_in: null,
    ...extra,
  };
}

describe("demo sign-in", () => {
  it("shows the account the app seeds, the password hidden until asked", () => {
    render(
      <DemoSignIn
        sessions={[
          session("frontend"),
          session("backend", {
            sign_in: { email: "admin@example.com", password: "change-me-Strong-Pass-1" },
          }),
        ]}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Demo sign-in/ }));
    const panel = screen.getByRole("dialog", { name: "Demo sign-in" });
    expect(within(panel).getByText("admin@example.com")).toBeInTheDocument();
    expect(within(panel).queryByText("change-me-Strong-Pass-1")).not.toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("button", { name: "Show the password" }));
    expect(within(panel).getByText("change-me-Strong-Pass-1")).toBeInTheDocument();
  });

  it("says nothing when the app seeds no account", () => {
    const { container } = render(<DemoSignIn sessions={[session("backend")]} />);
    expect(container).toBeEmptyDOMElement();
  });
});
