/**
 * A small Markdown parser for agent-written docs (architecture specs, ADRs). It produces a plain
 * AST that React renders as elements, so raw HTML in the source is shown as text and can never
 * execute. Supported: ATX headings, paragraphs, lists (one nesting level), fenced code,
 * blockquotes, rules, GFM tables, and inline code, bold, italic and links.
 */

export type Inline =
  | { t: "text"; v: string }
  | { t: "code"; v: string }
  | { t: "strong"; c: Inline[] }
  | { t: "em"; c: Inline[] }
  | { t: "link"; href: string; c: Inline[] };

export interface ListItem {
  content: Inline[];
  children: ListItem[];
}

export type Block =
  | { t: "heading"; level: 1 | 2 | 3 | 4 | 5 | 6; content: Inline[]; id: string }
  | { t: "paragraph"; content: Inline[] }
  | { t: "code"; lang: string | null; text: string }
  | { t: "list"; ordered: boolean; items: ListItem[] }
  | { t: "quote"; blocks: Block[] }
  | { t: "rule" }
  | {
      t: "table";
      header: Inline[][];
      align: ("left" | "center" | "right" | null)[];
      rows: Inline[][][];
    };

const SAFE_HREF = /^(https?:\/\/|mailto:|#|\/(?!\/)|\.{0,2}\/)/i;

/** Only http(s), mailto, fragments and relative paths; `javascript:` and friends become text. */
export function safeHref(href: string): string | null {
  const trimmed = href.trim();
  return SAFE_HREF.test(trimmed) ? trimmed : null;
}

interface Pattern {
  re: RegExp;
  build: (m: RegExpExecArray) => Inline | null;
}

const PATTERNS: Pattern[] = [
  { re: /`([^`]+)`/, build: (m) => ({ t: "code", v: m[1] ?? "" }) },
  {
    re: /\[([^\]]+)\]\(([^)\s]+)\)/,
    build: (m) => {
      const href = safeHref(m[2] ?? "");
      return href ? { t: "link", href, c: parseInline(m[1] ?? "") } : null;
    },
  },
  { re: /\*\*([^*]+)\*\*/, build: (m) => ({ t: "strong", c: parseInline(m[1] ?? "") }) },
  // Only asterisk emphasis: underscores are everywhere in identifiers (snake_case).
  { re: /\*([^*\s][^*]*)\*/, build: (m) => ({ t: "em", c: parseInline(m[1] ?? "") }) },
];

export function parseInline(source: string): Inline[] {
  const out: Inline[] = [];
  let rest = source;
  while (rest.length > 0) {
    let best: { index: number; match: RegExpExecArray; pattern: Pattern } | null = null;
    for (const pattern of PATTERNS) {
      const match = pattern.re.exec(rest);
      if (match && (best === null || match.index < best.index))
        best = { index: match.index, match, pattern };
    }
    if (!best) {
      out.push({ t: "text", v: rest });
      break;
    }
    if (best.index > 0) out.push({ t: "text", v: rest.slice(0, best.index) });
    const node = best.pattern.build(best.match);
    out.push(node ?? { t: "text", v: best.match[0] });
    rest = rest.slice(best.index + best.match[0].length);
  }
  return out;
}

export function slugify(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9\s-]/g, "")
    .trim()
    .replace(/\s+/g, "-")
    .slice(0, 80);
}

function plain(inline: Inline[]): string {
  return inline.map((n) => (n.t === "text" || n.t === "code" ? n.v : plain(n.c))).join("");
}

const HEADING = /^(#{1,6})\s+(.*?)\s*#*\s*$/;
const FENCE = /^(```|~~~)\s*([\w+#.-]*)\s*$/;
const BULLET = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
const TABLE_SEP = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;

function splitRow(line: string): string[] {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
  return trimmed.split("|").map((cell) => cell.trim());
}

export function parseMarkdown(source: string): Block[] {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  const usedIds = new Map<string, number>();
  let i = 0;

  const uniqueId = (text: string) => {
    const base = slugify(text) || "section";
    const count = usedIds.get(base) ?? 0;
    usedIds.set(base, count + 1);
    return count === 0 ? base : `${base}-${String(count)}`;
  };

  while (i < lines.length) {
    const line = lines[i] ?? "";
    if (!line.trim()) {
      i += 1;
      continue;
    }
    const fence = FENCE.exec(line);
    if (fence) {
      const marker = fence[1] ?? "```";
      const body: string[] = [];
      i += 1;
      while (i < lines.length && !(lines[i] ?? "").trim().startsWith(marker)) {
        body.push(lines[i] ?? "");
        i += 1;
      }
      i += 1; // closing fence (or end of input)
      const lang = fence[2] ?? "";
      blocks.push({ t: "code", lang: lang === "" ? null : lang, text: body.join("\n") });
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      const level = Math.min(6, (heading[1] ?? "#").length) as 1 | 2 | 3 | 4 | 5 | 6;
      const content = parseInline(heading[2] ?? "");
      blocks.push({ t: "heading", level, content, id: uniqueId(plain(content)) });
      i += 1;
      continue;
    }
    if (RULE.test(line)) {
      blocks.push({ t: "rule" });
      i += 1;
      continue;
    }
    if (line.trimStart().startsWith(">")) {
      const quoted: string[] = [];
      while (i < lines.length && (lines[i] ?? "").trimStart().startsWith(">")) {
        quoted.push((lines[i] ?? "").trimStart().replace(/^>\s?/, ""));
        i += 1;
      }
      blocks.push({ t: "quote", blocks: parseMarkdown(quoted.join("\n")) });
      continue;
    }
    if (line.includes("|") && TABLE_SEP.test(lines[i + 1] ?? "")) {
      const header = splitRow(line).map(parseInline);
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
        rows.push(splitRow(lines[i] ?? "").map(parseInline));
        i += 1;
      }
      blocks.push({ t: "table", header, align, rows });
      continue;
    }
    const bullet = BULLET.exec(line);
    if (bullet) {
      const ordered = /\d/.test(bullet[2] ?? "");
      const baseIndent = (bullet[1] ?? "").length;
      const items: ListItem[] = [];
      while (i < lines.length) {
        const current = BULLET.exec(lines[i] ?? "");
        if (!current) {
          const continuation = lines[i] ?? "";
          const last = items[items.length - 1];
          if (continuation.trim() && /^\s{2,}/.test(continuation) && last) {
            last.content.push({ t: "text", v: " " }, ...parseInline(continuation.trim()));
            i += 1;
            continue;
          }
          break;
        }
        const indent = (current[1] ?? "").length;
        const item: ListItem = { content: parseInline(current[3] ?? ""), children: [] };
        const parent = items[items.length - 1];
        if (indent > baseIndent && parent) parent.children.push(item);
        else items.push(item);
        i += 1;
      }
      blocks.push({ t: "list", ordered, items });
      continue;
    }
    const paragraph: string[] = [];
    while (i < lines.length) {
      const current = lines[i] ?? "";
      if (
        !current.trim() ||
        HEADING.test(current) ||
        FENCE.test(current) ||
        BULLET.test(current) ||
        current.trimStart().startsWith(">")
      )
        break;
      paragraph.push(current.trim());
      i += 1;
    }
    blocks.push({ t: "paragraph", content: parseInline(paragraph.join(" ")) });
  }
  return blocks;
}
