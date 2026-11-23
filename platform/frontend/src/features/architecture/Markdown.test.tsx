import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Markdown, Outline } from "@/features/architecture/Markdown";

const DOC = [
  "# Overview",
  "",
  "Read the [requirements](../requirements.md#scope), the [site](https://example.com) and",
  "[goals](#goals).",
  "",
  "## Goals",
  "",
  "- [x] Ship the API",
  "- [ ] Write the docs",
  "",
  "## Stack",
  "",
  "| Layer | Choice |",
  "|-------|--------|",
  "| API | FastAPI |",
  "",
  "```python",
  "print('hi')",
  "```",
  "",
  "## Risks",
  "",
  "![Diagram](./diagram.png) ![Remote](https://example.com/x.png)",
  "",
  "<script>alert(1)</script>",
].join("\n");

describe("Markdown renderer", () => {
  it("renders tables in a scrollable region and code with a language and copy button", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    render(<Markdown source={DOC} />);
    const region = screen.getByRole("region", { name: "Table" });
    expect(within(region).getByRole("columnheader", { name: "Layer" })).toBeInTheDocument();
    expect(within(region).getByRole("cell", { name: "FastAPI" })).toBeInTheDocument();
    expect(screen.getByText("python")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Copy code/ }));
    expect(writeText).toHaveBeenCalledWith("print('hi')");
    expect(await screen.findByText("Copied")).toBeInTheDocument();
  });

  it("opens external links in a new tab and relative links in the workspace", () => {
    const onOpenFile = vi.fn();
    render(
      <Markdown source={DOC} docPath="docs/architecture/overview.md" onOpenFile={onOpenFile} />,
    );
    const site = screen.getByRole("link", { name: "site" });
    expect(site).toHaveAttribute("target", "_blank");
    expect(site).toHaveAttribute("rel", "noopener noreferrer");
    fireEvent.click(screen.getByRole("link", { name: "requirements" }));
    expect(onOpenFile).toHaveBeenCalledWith("docs/requirements.md");
  });

  it("shows relative links as text when the document is not a workspace file", () => {
    render(<Markdown source={DOC} />);
    expect(screen.queryByRole("link", { name: "requirements" })).not.toBeInTheDocument();
    expect(screen.getByText("requirements")).toBeInTheDocument();
  });

  it("renders task items as read-only checkboxes and keeps raw HTML as text", () => {
    const { container } = render(<Markdown source={DOC} />);
    const boxes = screen.getAllByRole("checkbox");
    expect(boxes.map((b) => (b as HTMLInputElement).checked)).toEqual([true, false]);
    expect(boxes.every((b) => (b as HTMLInputElement).disabled)).toBe(true);
    expect(screen.getByText("<script>alert(1)</script>")).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
  });

  it("loads only workspace images it is given a URL for; others show their alt text", () => {
    const imageUrl = vi.fn((path: string) => `/raw?path=${path}`);
    render(<Markdown source={DOC} docPath="docs/overview.md" imageUrl={imageUrl} />);
    expect(screen.getByRole("img", { name: "Diagram" })).toHaveAttribute(
      "src",
      "/raw?path=docs/diagram.png",
    );
    expect(screen.queryByRole("img", { name: "Remote" })).not.toBeInTheDocument();
    expect(screen.getByText("Remote")).toBeInTheDocument();
  });

  it("lists sections for a long document and scrolls to them", () => {
    const scrollTo = vi.fn();
    vi.stubGlobal("scrollTo", scrollTo);
    render(<Markdown source={DOC} toc idPrefix="md-" />);
    const nav = screen.getByRole("navigation", { name: "On this page" });
    expect(
      within(nav)
        .getAllByRole("link")
        .map((a) => a.textContent),
    ).toEqual(["Goals", "Stack", "Risks"]);
    expect(screen.getByRole("heading", { name: "Goals", level: 2 })).toHaveAttribute(
      "id",
      "md-goals",
    );
    fireEvent.click(within(nav).getByRole("link", { name: "Stack" }));
    expect(scrollTo).toHaveBeenCalled(); // no pane of its own: the page scrolls
    expect(screen.getByRole("heading", { name: "Stack", level: 2 })).toBeInTheDocument();
    expect(
      document.querySelector('a[title="Link to this section"][href="#md-stack"]'),
    ).not.toBeNull();
  });

  it("scrolls only the pane the document scrolls in, never the frame around it", () => {
    // The Code Editor: a frame that hides its overflow, around a preview pane that scrolls.
    // `scrollIntoView` used to scroll the frame too, pushing the editor's toolbars out of view.
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    const pageScroll = vi.fn();
    vi.stubGlobal("scrollTo", pageScroll);
    render(
      <div data-testid="frame" style={{ overflow: "hidden", height: "600px" }}>
        <div data-testid="pane" style={{ overflowY: "auto", height: "500px" }}>
          <Markdown source={DOC} toc idPrefix="md-" />
        </div>
      </div>,
    );
    const frame = screen.getByTestId("frame");
    const pane = screen.getByTestId("pane");
    Object.defineProperty(pane, "scrollHeight", { configurable: true, value: 2000 });
    Object.defineProperty(pane, "clientHeight", { configurable: true, value: 500 });
    pane.scrollTop = 100;
    pane.getBoundingClientRect = () => ({ top: 80 }) as DOMRect;
    const heading = screen.getByRole("heading", { name: "Stack", level: 2 });
    heading.getBoundingClientRect = () => ({ top: 700 }) as DOMRect;

    const nav = screen.getByRole("navigation", { name: "On this page" });
    fireEvent.click(within(nav).getByRole("link", { name: "Stack" }));

    // 700 - 80 + 100 - 16: the heading 16 px below the pane's top.
    expect(pane.scrollTop).toBe(704);
    expect(frame.scrollTop).toBe(0);
    expect(scrollIntoView).not.toHaveBeenCalled();
    expect(pageScroll).not.toHaveBeenCalled();
  });

  it("leaves short documents without a contents list", () => {
    render(<Markdown source={"# Title\n\n## One\n\ntext"} toc />);
    expect(screen.queryByRole("navigation", { name: "On this page" })).not.toBeInTheDocument();
  });

  it("outlines headings as plain links", () => {
    render(<Outline source={"# A [link](https://x.test)\n\n## B"} />);
    const nav = screen.getByRole("navigation", { name: "Document outline" });
    expect(
      within(nav)
        .getAllByRole("link")
        .map((a) => a.textContent),
    ).toEqual(["A link", "B"]);
  });
});
