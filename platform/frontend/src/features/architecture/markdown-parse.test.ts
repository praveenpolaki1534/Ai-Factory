import { describe, expect, it } from "vitest";

import {
  type Block,
  headingsOf,
  parseInline,
  parseMarkdown,
  resolveLink,
  safeHref,
  slugify,
  splitRow,
} from "@/features/architecture/markdown-parse";

function only<T extends Block["t"]>(blocks: Block[], t: T): Extract<Block, { t: T }> {
  const block = blocks.find((b) => b.t === t);
  if (!block) throw new Error(`no ${t} block`);
  return block as Extract<Block, { t: T }>;
}

describe("markdown parser", () => {
  it("reads GFM tables with alignment, escaped pipes and pipes inside code", () => {
    const table = only(
      parseMarkdown(
        [
          "| Name | Rule | Count |",
          "|:-----|:----:|------:|",
          "| a \\| b | `x | y` | 3 |",
          "| short |",
        ].join("\n"),
      ),
      "table",
    );
    expect(table.align).toEqual(["left", "center", "right"]);
    expect(table.rows[0]?.[0]).toEqual([{ t: "text", v: "a | b" }]);
    expect(table.rows[0]?.[1]).toEqual([{ t: "code", v: "x | y" }]);
    // A short row is padded to the header's width.
    expect(table.rows[1]).toHaveLength(3);
    expect(splitRow("| a | b |")).toEqual(["a", "b"]);
  });

  it("keeps a fenced block's language and text verbatim", () => {
    const code = only(parseMarkdown("```ts title=app.ts\nconst a = 1;\n  <b>x</b>\n```"), "code");
    expect(code.lang).toBe("ts");
    expect(code.text).toBe("const a = 1;\n  <b>x</b>");
  });

  it("parses nested lists, task items and ordered starts", () => {
    const list = only(
      parseMarkdown(
        ["3. first", "4. second", "   - [x] done", "   - [ ] open", "     more text"].join("\n"),
      ),
      "list",
    );
    expect(list.ordered).toBe(true);
    expect(list.start).toBe(3);
    expect(list.items).toHaveLength(2);
    const nested = list.items[1]?.children[0];
    expect(nested?.t).toBe("list");
    if (nested?.t !== "list") return;
    expect(nested.items.map((i) => i.checked)).toEqual([true, false]);
    expect(nested.items[1]?.content).toEqual([{ t: "text", v: "open more text" }]);
  });

  it("gives headings unique GitHub-style ids, including setext headings", () => {
    const blocks = parseMarkdown("# Overview\n\nIntro\n=====\n\n## A & B\n\n## A & B");
    expect(headingsOf(blocks).map((h) => h.id)).toEqual(["overview", "intro", "a--b", "a--b-1"]);
    expect(slugify("Données d'API v2")).toBe("données-dapi-v2");
  });

  it("reads blockquote alerts and drops HTML comments", () => {
    const blocks = parseMarkdown("<!-- aif:plan-mode:ultra -->\n> [!WARNING]\n> Mind the gap");
    expect(blocks).toHaveLength(1);
    const quote = only(blocks, "quote");
    expect(quote.kind).toBe("warning");
    expect(quote.blocks[0]).toEqual({
      t: "paragraph",
      content: [{ t: "text", v: "Mind the gap" }],
    });
  });

  it("parses inline images, autolinks, strikethrough, escapes and hard breaks", () => {
    expect(parseInline("![Logo](./logo.png) ~~old~~ \\*literal\\*")).toEqual([
      { t: "image", src: "./logo.png", alt: "Logo" },
      { t: "text", v: " " },
      { t: "del", c: [{ t: "text", v: "old" }] },
      { t: "text", v: " *literal*" },
    ]);
    expect(parseInline("see https://example.com/docs.")).toEqual([
      { t: "text", v: "see " },
      {
        t: "link",
        href: "https://example.com/docs",
        c: [{ t: "text", v: "https://example.com/docs" }],
      },
      { t: "text", v: "." },
    ]);
    const paragraph = only(parseMarkdown("line one  \nline two"), "paragraph");
    expect(paragraph.content.map((n) => n.t)).toEqual(["text", "br", "text"]);
  });

  it("never lets a script URL become a link", () => {
    expect(safeHref("javascript:alert(1)")).toBeNull();
    expect(safeHref("\u0001javascript:alert(1)")).toBeNull();
    expect(safeHref("//evil.example/x")).toBeNull();
    expect(safeHref("docs/requirements.md")).toBe("docs/requirements.md");
    expect(parseInline("[x](javascript:alert(1))")).toEqual([
      { t: "text", v: "[x](javascript:alert(1))" },
    ]);
    // Raw HTML stays text.
    expect(parseInline("<img src=x onerror=alert(1)>")).toEqual([
      { t: "text", v: "<img src=x onerror=alert(1)>" },
    ]);
  });

  it("resolves relative links against the document's folder", () => {
    expect(resolveLink("../requirements.md#scope", "docs/architecture/overview.md")).toEqual({
      kind: "file",
      path: "docs/requirements.md",
      anchor: "scope",
    });
    expect(resolveLink("/README.md", "docs/a.md")).toEqual({
      kind: "file",
      path: "README.md",
      anchor: null,
    });
    expect(resolveLink("overview.md#goals", "docs/overview.md")).toEqual({
      kind: "anchor",
      id: "goals",
    });
    expect(resolveLink("../../../x.md", "docs/a.md")).toBeNull();
    expect(resolveLink("other.md", null)).toBeNull();
    expect(resolveLink("https://example.com", null)).toEqual({
      kind: "external",
      href: "https://example.com",
    });
  });
});
