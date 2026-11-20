/**
 * A small Markdown parser for agent-written docs (architecture specs, ADRs, READMEs). It produces a
 * plain AST that React renders as elements, so raw HTML in the source is shown as text and can
 * never execute. Supported: ATX and setext headings, paragraphs with hard breaks, nested ordered and
 * bulleted lists, task lists, fenced code, blockquotes (with GitHub alert labels), rules, GFM
 * tables, and inline code, bold, italic, strikethrough, links, autolinks and images. HTML comments
 * on their own lines are dropped (they are notes for tools, never content).
 */

export type Inline =
  | { t: "text"; v: string }
  | { t: "code"; v: string }
  | { t: "strong"; c: Inline[] }
  | { t: "em"; c: Inline[] }
  | { t: "del"; c: Inline[] }
  | { t: "link"; href: string; c: Inline[] }
  | { t: "image"; src: string; alt: string }
  | { t: "br" };

export interface ListItem {
  content: Inline[];
  /** `true`/`false` for a task list item (`- [x]` / `- [ ]`), else `null`. */
  checked: boolean | null;
  /** Nested lists, code and further paragraphs that belong to the item. */
  children: Block[];
}

export type QuoteKind = "note" | "tip" | "important" | "warning" | "caution";

export type Block =
  | { t: "heading"; level: 1 | 2 | 3 | 4 | 5 | 6; content: Inline[]; id: string }
  | { t: "paragraph"; content: Inline[] }
  | { t: "code"; lang: string | null; text: string }
  | { t: "list"; ordered: boolean; start: number; items: ListItem[] }
  | { t: "quote"; kind: QuoteKind | null; blocks: Block[] }
  | { t: "rule" }
  | {
      t: "table";
      header: Inline[][];
      align: ("left" | "center" | "right" | null)[];
      rows: Inline[][][];
    };

export type HeadingBlock = Extract<Block, { t: "heading" }>;

const SCHEME = /^([a-z][a-z0-9+.-]*):/i;
const SAFE_SCHEMES = new Set(["http", "https", "mailto"]);

/**
 * Only http(s), mailto, fragments and relative paths; `javascript:` and friends become text.
 * Control characters and spaces are refused too: browsers strip some of them before reading the
 * scheme, which would let `\u0001javascript:` through a plain prefix check.
 */
export function safeHref(href: string): string | null {
  const trimmed = href.trim();
  // eslint-disable-next-line no-control-regex -- refusing control characters is the point
  if (trimmed === "" || /[\u0000- \u007f]/.test(trimmed)) return null;
  if (trimmed.startsWith("//")) return null; // protocol-relative: another host
  const scheme = SCHEME.exec(trimmed);
  if (scheme) return SAFE_SCHEMES.has((scheme[1] ?? "").toLowerCase()) ? trimmed : null;
  return trimmed;
}

/** Image sources: https or a relative path; whoever renders decides whether to load it. */
export function safeImageSrc(src: string): string | null {
  const href = safeHref(src);
  if (href === null || /^mailto:/i.test(href) || href.startsWith("#")) return null;
  return href;
}

interface Pattern {
  re: RegExp;
  /** Skipped inside link text: a link can't hold another link. */
  link?: boolean;
  build: (m: RegExpExecArray, inLink: boolean) => Inline | null;
}

const PATTERNS: Pattern[] = [
  // Backslash escapes keep the next punctuation character literal.
  { re: /\\([!-/:-@[-`{-~])/, build: (m) => ({ t: "text", v: m[1] ?? "" }) },
  {
    re: /(`+)([^`]|[^`][\s\S]*?[^`])\1(?!`)/,
    build: (m) => {
      const body = m[2] ?? "";
      const padded = body.length > 2 && body.startsWith(" ") && body.endsWith(" ");
      return { t: "code", v: padded ? body.slice(1, -1) : body };
    },
  },
  {
    re: /!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+"[^"]*")?\s*\)/,
    build: (m) => {
      const src = safeImageSrc(m[2] ?? "");
      const alt = m[1] ?? "";
      return src ? { t: "image", src, alt } : { t: "text", v: alt };
    },
  },
  {
    re: /\[((?:[^[\]]|\[[^\]]*\])+)\]\(\s*<?([^)\s>]+)>?(?:\s+"[^"]*")?\s*\)/,
    link: true,
    build: (m) => {
      const href = safeHref(m[2] ?? "");
      return href ? { t: "link", href, c: parseInline(m[1] ?? "", true) } : null;
    },
  },
  {
    re: /<((?:https?:\/\/|mailto:)[^>\s]+)>/i,
    link: true,
    build: (m) => {
      const href = safeHref(m[1] ?? "");
      return href ? { t: "link", href, c: [{ t: "text", v: m[1] ?? "" }] } : null;
    },
  },
  {
    re: /\bhttps?:\/\/[^\s<]*[^\s<.,:;"')\]*_~]/i,
    link: true,
    build: (m) => {
      const href = safeHref(m[0]);
      return href ? { t: "link", href, c: [{ t: "text", v: m[0] }] } : null;
    },
  },
  {
    re: /\*\*(?=\S)([\s\S]*?\S)\*\*/,
    build: (m, inLink) => ({ t: "strong", c: parseInline(m[1] ?? "", inLink) }),
  },
  // Only asterisk emphasis: underscores are everywhere in identifiers (snake_case).
  {
    re: /\*([^*\s][^*]*?)\*/,
    build: (m, inLink) => ({ t: "em", c: parseInline(m[1] ?? "", inLink) }),
  },
  {
    re: /~~(?=\S)([\s\S]*?\S)~~/,
    build: (m, inLink) => ({ t: "del", c: parseInline(m[1] ?? "", inLink) }),
  },
  // Hard line breaks reach here as "\n" (see `paragraphInline`).
  { re: /\n/, build: () => ({ t: "br" }) },
];

export function parseInline(source: string, inLink = false): Inline[] {
  const out: Inline[] = [];
  const push = (node: Inline) => {
    const last = out[out.length - 1];
    if (node.t === "text" && last?.t === "text") last.v += node.v;
    else out.push(node);
  };
  let rest = source;
  while (rest.length > 0) {
    let best: { index: number; match: RegExpExecArray; pattern: Pattern } | null = null;
    for (const pattern of PATTERNS) {
      if (inLink && pattern.link) continue;
      const match = pattern.re.exec(rest);
      if (match && (best === null || match.index < best.index))
        best = { index: match.index, match, pattern };
    }
    if (!best) {
      push({ t: "text", v: rest });
      break;
    }
    if (best.index > 0) push({ t: "text", v: rest.slice(0, best.index) });
    const node = best.pattern.build(best.match, inLink);
    push(node ?? { t: "text", v: best.match[0] });
    rest = rest.slice(best.index + best.match[0].length);
  }
  return out;
}

/** GitHub-style heading ids: lower case, punctuation dropped, each space becomes a hyphen. */
export function slugify(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s_-]/gu, "")
    .replace(/\s/g, "-")
    .slice(0, 80);
}

export function plainText(inline: Inline[]): string {
  return inline
    .map((n) =>
      n.t === "text" || n.t === "code"
        ? n.v
        : n.t === "image"
          ? n.alt
          : n.t === "br"
            ? " "
            : plainText(n.c),
    )
    .join("");
}

const HEADING = /^ {0,3}(#{1,6})(?:\s+(.*?))?\s*$/;
const FENCE = /^(\s*)(`{3,}|~{3,})\s*([^\s`]*)[^`]*$/;
const BULLET = /^(\s*)([-*+]|\d{1,9}[.)])(?:\s+(.*)|\s*)$/;
const RULE = /^ {0,3}([-*_])(\s*\1){2,}\s*$/;
const TABLE_SEP = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;
const SETEXT = /^ {0,3}(=+|-+)\s*$/;
const TASK = /^\[([ xX])\]\s+/;
const ALERT = /^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$/i;

function isQuote(line: string): boolean {
  return /^ {0,3}>/.test(line);
}

function isTableStart(line: string, next: string | undefined): boolean {
  return line.includes("|") && next !== undefined && next.includes("-") && TABLE_SEP.test(next);
}

/** Split a table row on unescaped pipes outside inline code. */
export function splitRow(line: string): string[] {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|") && !trimmed.endsWith("\\|")) trimmed = trimmed.slice(0, -1);
  const cells: string[] = [];
  let cell = "";
  let inCode = false;
  for (let i = 0; i < trimmed.length; i += 1) {
    const char = trimmed.charAt(i);
    if (char === "\\" && trimmed.charAt(i + 1) === "|") {
      cell += "|";
      i += 1;
    } else if (char === "`") {
      inCode = !inCode;
      cell += char;
    } else if (char === "|" && !inCode) {
      cells.push(cell.trim());
      cell = "";
    } else {
      cell += char;
    }
  }
  cells.push(cell.trim());
  return cells;
}

/** Paragraph lines joined with spaces; a line ending in two spaces or `\` breaks the line. */
function paragraphInline(lines: string[]): Inline[] {
  let text = "";
  lines.forEach((raw, index) => {
    const hard = / {2,}$/.test(raw) || /\\$/.test(raw.trimEnd());
    const line = raw.trim().replace(/\\$/, "");
    text += line;
    if (index < lines.length - 1) text += hard ? "\n" : " ";
  });
  return parseInline(text);
}

function indentOf(line: string): number {
  const match = /^[ \t]*/.exec(line);
  return (match?.[0] ?? "").replace(/\t/g, "    ").length;
}

/** Remove up to `count` columns of leading indentation. */
function dedent(line: string, count: number): string {
  let removed = 0;
  let i = 0;
  while (i < line.length && removed < count) {
    const char = line.charAt(i);
    if (char === " ") removed += 1;
    else if (char === "\t") removed += 4;
    else break;
    i += 1;
  }
  return line.slice(i);
}

interface Context {
  usedIds: Map<string, number>;
}

function uniqueId(ctx: Context, text: string): string {
  const base = slugify(text) || "section";
  const count = ctx.usedIds.get(base) ?? 0;
  ctx.usedIds.set(base, count + 1);
  return count === 0 ? base : `${base}-${String(count)}`;
}

/** A list item that may cut a paragraph short: not empty, and numbered lists only from 1. */
function startsList(line: string): boolean {
  const bullet = BULLET.exec(line);
  if (!bullet || !(bullet[3] ?? "").trim()) return false;
  return !/\d/.test(bullet[2] ?? "") || Number.parseInt(bullet[2] ?? "", 10) === 1;
}

/** Whether `line` starts a block that ends a paragraph or a lazy list continuation. */
function interrupts(line: string, next: string | undefined): boolean {
  return (
    HEADING.test(line) ||
    FENCE.test(line) ||
    startsList(line) ||
    isQuote(line) ||
    RULE.test(line) ||
    line.trimStart().startsWith("<!--") ||
    isTableStart(line, next)
  );
}

function parseList(lines: string[], start: number, ctx: Context): { block: Block; next: number } {
  const first = BULLET.exec(lines[start] ?? "");
  const baseIndent = indentOf(first?.[1] ?? "");
  const firstMarker = first?.[2] ?? "-";
  const ordered = /\d/.test(firstMarker);
  const items: ListItem[] = [];
  let i = start;

  while (i < lines.length) {
    const bullet = BULLET.exec(lines[i] ?? "");
    if (!bullet || indentOf(bullet[1] ?? "") > baseIndent + 1) break;
    if (/\d/.test(bullet[2] ?? "") !== ordered) break; // a different kind of list starts here
    const contentIndent = indentOf(bullet[1] ?? "") + (bullet[2] ?? "").length + 1;
    const body: string[] = [bullet[3] ?? ""];
    i += 1;
    while (i < lines.length) {
      const line = lines[i] ?? "";
      if (!line.trim()) {
        // A blank line keeps the item open only if indented content follows it.
        let j = i;
        while (j < lines.length && !(lines[j] ?? "").trim()) j += 1;
        if (j < lines.length && indentOf(lines[j] ?? "") > baseIndent + 1) {
          for (; i < j; i += 1) body.push("");
          continue;
        }
        break;
      }
      const indent = indentOf(line);
      if (indent > baseIndent + 1) {
        body.push(dedent(line, Math.min(indent, contentIndent)));
        i += 1;
        continue;
      }
      if (BULLET.test(line)) break; // the next item of this list (or of an outer one)
      const previous = body[body.length - 1] ?? "";
      if (previous.trim() && !interrupts(line, lines[i + 1])) {
        body.push(line.trim()); // lazy continuation of the item's paragraph
        i += 1;
        continue;
      }
      break;
    }

    let checked: boolean | null = null;
    const task = TASK.exec(body[0] ?? "");
    if (task) {
      checked = (task[1] ?? " ") !== " ";
      body[0] = (body[0] ?? "").slice(task[0].length);
    }
    const blocks = parseBlocks(body, ctx);
    const head = blocks[0];
    if (head?.t === "paragraph") {
      items.push({ content: head.content, checked, children: blocks.slice(1) });
    } else {
      items.push({ content: [], checked, children: blocks });
    }

    // Blank lines between items keep the list going.
    let j = i;
    while (j < lines.length && !(lines[j] ?? "").trim()) j += 1;
    const following = BULLET.exec(lines[j] ?? "");
    if (j > i && following && indentOf(following[1] ?? "") <= baseIndent + 1) i = j;
  }

  const startNo = ordered ? Number.parseInt(firstMarker, 10) : 1;
  return {
    block: { t: "list", ordered, start: Number.isFinite(startNo) ? startNo : 1, items },
    next: i,
  };
}

function parseBlocks(lines: string[], ctx: Context): Block[] {
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i] ?? "";
    if (!line.trim()) {
      i += 1;
      continue;
    }
    if (line.trimStart().startsWith("<!--")) {
      // Comments are notes for tools (plan markers and the like): skip them whole.
      while (i < lines.length && !(lines[i] ?? "").includes("-->")) i += 1;
      i += 1;
      continue;
    }
    const fence = FENCE.exec(line);
    if (fence) {
      const indent = indentOf(fence[1] ?? "");
      const marker = fence[2] ?? "```";
      const body: string[] = [];
      i += 1;
      while (i < lines.length) {
        const current = (lines[i] ?? "").trim();
        if (current.startsWith(marker) && current.replace(/[`~]/g, "") === "") break;
        body.push(dedent(lines[i] ?? "", indent));
        i += 1;
      }
      i += 1; // closing fence (or end of input)
      const lang = fence[3] ?? "";
      blocks.push({ t: "code", lang: lang === "" ? null : lang, text: body.join("\n") });
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      const level = Math.min(6, (heading[1] ?? "#").length) as 1 | 2 | 3 | 4 | 5 | 6;
      const text = (heading[2] ?? "").replace(/\s+#+$/, "");
      const content = parseInline(text);
      blocks.push({ t: "heading", level, content, id: uniqueId(ctx, plainText(content)) });
      i += 1;
      continue;
    }
    if (RULE.test(line)) {
      blocks.push({ t: "rule" });
      i += 1;
      continue;
    }
    if (isQuote(line)) {
      const quoted: string[] = [];
      while (i < lines.length && isQuote(lines[i] ?? "")) {
        quoted.push((lines[i] ?? "").replace(/^ {0,3}>\s?/, ""));
        i += 1;
      }
      const alert = ALERT.exec(quoted[0] ?? "");
      const kind = alert ? ((alert[1] ?? "").toLowerCase() as QuoteKind) : null;
      blocks.push({ t: "quote", kind, blocks: parseBlocks(alert ? quoted.slice(1) : quoted, ctx) });
      continue;
    }
    if (isTableStart(line, lines[i + 1])) {
      const header = splitRow(line);
      const align = splitRow(lines[i + 1] ?? "").map((cell) =>
        cell.startsWith(":") && cell.endsWith(":")
          ? "center"
          : cell.endsWith(":")
            ? "right"
            : cell.startsWith(":")
              ? "left"
              : null,
      );
      i += 2;
      const rows: Inline[][][] = [];
      while (i < lines.length && (lines[i] ?? "").includes("|") && (lines[i] ?? "").trim()) {
        const cells = splitRow(lines[i] ?? "");
        rows.push(header.map((_, c) => parseInline(cells[c] ?? "")));
        i += 1;
      }
      blocks.push({
        t: "table",
        header: header.map((cell) => parseInline(cell)),
        align: header.map((_, c) => align[c] ?? null),
        rows,
      });
      continue;
    }
    if (BULLET.test(line)) {
      const { block, next } = parseList(lines, i, ctx);
      blocks.push(block);
      i = next;
      continue;
    }
    const paragraph: string[] = [];
    let setext: 1 | 2 | null = null;
    while (i < lines.length) {
      const current = lines[i] ?? "";
      if (!current.trim()) break;
      if (paragraph.length > 0 && SETEXT.test(current)) {
        setext = current.trim().startsWith("=") ? 1 : 2;
        i += 1;
        break;
      }
      if (paragraph.length > 0 && interrupts(current, lines[i + 1])) break;
      paragraph.push(current);
      i += 1;
    }
    if (setext) {
      const content = paragraphInline(paragraph);
      blocks.push({ t: "heading", level: setext, content, id: uniqueId(ctx, plainText(content)) });
    } else {
      blocks.push({ t: "paragraph", content: paragraphInline(paragraph) });
    }
  }
  return blocks;
}

export function parseMarkdown(source: string): Block[] {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  return parseBlocks(lines, { usedIds: new Map() });
}

/** Every heading in document order, including those nested in lists and quotes. */
export function headingsOf(blocks: Block[]): HeadingBlock[] {
  const out: HeadingBlock[] = [];
  const visit = (list: Block[]) => {
    for (const block of list) {
      if (block.t === "heading") out.push(block);
      else if (block.t === "quote") visit(block.blocks);
      else if (block.t === "list") for (const item of block.items) visit(item.children);
    }
  };
  visit(blocks);
  return out;
}

export type LinkTarget =
  | { kind: "external"; href: string }
  | { kind: "anchor"; id: string }
  | { kind: "file"; path: string; anchor: string | null };

function safeDecode(text: string): string {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

/**
 * Resolve a workspace path the way a repository host does: `/x` from the root, anything else from
 * the document's folder. Returns null for a path that climbs out of the workspace.
 */
export function resolveWorkspacePath(docPath: string, relative: string): string | null {
  const parts = relative.startsWith("/") ? [] : docPath.split("/").slice(0, -1).filter(Boolean);
  for (const segment of relative.split("/")) {
    if (segment === "" || segment === ".") continue;
    if (segment === "..") {
      if (parts.length === 0) return null;
      parts.pop();
    } else {
      parts.push(segment);
    }
  }
  return parts.length > 0 ? parts.join("/") : null;
}

/**
 * What a (safe) link points at, seen from the document at `docPath`: another site, a heading in
 * this document, or a workspace file. `docPath` null means the document is not a workspace file,
 * so relative links have nothing to resolve against.
 */
export function resolveLink(href: string, docPath: string | null): LinkTarget | null {
  if (SCHEME.test(href)) return { kind: "external", href };
  if (href.startsWith("#")) return { kind: "anchor", id: safeDecode(href.slice(1)) };
  if (docPath === null) return null;
  const hashAt = href.indexOf("#");
  const anchor = hashAt >= 0 ? safeDecode(href.slice(hashAt + 1)) || null : null;
  const pathPart = (hashAt >= 0 ? href.slice(0, hashAt) : href).replace(/\?.*$/, "");
  const path = resolveWorkspacePath(docPath, safeDecode(pathPart));
  if (path === null) return null;
  if (path === docPath && anchor) return { kind: "anchor", id: anchor };
  return { kind: "file", path, anchor };
}
