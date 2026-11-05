import { Fragment, useMemo } from "react";

import {
  type Block,
  type Inline,
  type ListItem,
  parseMarkdown,
} from "@/features/architecture/markdown-parse";
import { cn } from "@/lib/utils";

function Inlines({ nodes }: { nodes: Inline[] }) {
  return (
    <>
      {nodes.map((node, i) => {
        switch (node.t) {
          case "text":
            return <Fragment key={i}>{node.v}</Fragment>;
          case "code":
            return (
              <code key={i} className="rounded bg-muted px-1 py-0.5 font-mono text-[0.85em]">
                {node.v}
              </code>
            );
          case "strong":
            return (
              <strong key={i} className="font-semibold">
                <Inlines nodes={node.c} />
              </strong>
            );
          case "em":
            return (
              <em key={i}>
                <Inlines nodes={node.c} />
              </em>
            );
          case "link": {
            const external = /^https?:\/\//i.test(node.href);
            return (
              <a
                key={i}
                href={node.href}
                className="text-accent underline-offset-2 hover:underline"
                {...(external ? { target: "_blank", rel: "noopener noreferrer" } : {})}
              >
                <Inlines nodes={node.c} />
              </a>
            );
          }
          default:
            return null;
        }
      })}
    </>
  );
}

const HEADING_CLASS: Record<number, string> = {
  1: "mt-2 text-2xl font-bold tracking-tight",
  2: "mt-8 border-b border-border pb-1.5 text-xl font-semibold",
  3: "mt-6 text-lg font-semibold",
  4: "mt-5 font-semibold",
  5: "mt-4 text-sm font-semibold",
  6: "mt-4 text-sm font-medium text-muted-foreground",
};

function List({ ordered, items }: { ordered: boolean; items: ListItem[] }) {
  const Tag = ordered ? "ol" : "ul";
  return (
    <Tag className={cn("space-y-1 pl-6", ordered ? "list-decimal" : "list-disc")}>
      {items.map((item, i) => (
        <li key={i}>
          <Inlines nodes={item.content} />
          {item.children.length > 0 ? <List ordered={ordered} items={item.children} /> : null}
        </li>
      ))}
    </Tag>
  );
}

function Blocks({ blocks }: { blocks: Block[] }) {
  return (
    <>
      {blocks.map((block, i) => {
        switch (block.t) {
          case "heading": {
            const Tag = `h${String(block.level)}` as "h1";
            return (
              <Tag key={i} id={block.id} className={cn("scroll-mt-20", HEADING_CLASS[block.level])}>
                <Inlines nodes={block.content} />
              </Tag>
            );
          }
          case "paragraph":
            return (
              <p key={i} className="leading-7">
                <Inlines nodes={block.content} />
              </p>
            );
          case "code":
            return (
              <pre
                key={i}
                className="ide-scroll overflow-x-auto rounded-md bg-ide-bg p-4 font-mono text-[13px] leading-6 text-ide-foreground"
                aria-label={block.lang ? `${block.lang} code` : "Code"}
              >
                <code>{block.text}</code>
              </pre>
            );
          case "list":
            return <List key={i} ordered={block.ordered} items={block.items} />;
          case "quote":
            return (
              <blockquote
                key={i}
                className="space-y-3 border-l-2 border-accent pl-4 text-muted-foreground"
              >
                <Blocks blocks={block.blocks} />
              </blockquote>
            );
          case "rule":
            return <hr key={i} className="border-border" />;
          case "table":
            return (
              <div key={i} className="overflow-x-auto">
                <table className="w-full border-collapse text-sm">
                  <thead>
                    <tr>
                      {block.header.map((cell, c) => (
                        <th
                          key={c}
                          scope="col"
                          className="border-b border-border px-3 py-2 text-left font-medium"
                          style={{ textAlign: block.align[c] ?? "left" }}
                        >
                          <Inlines nodes={cell} />
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {block.rows.map((row, r) => (
                      <tr key={r} className="border-b border-border last:border-0">
                        {row.map((cell, c) => (
                          <td
                            key={c}
                            className="px-3 py-2 align-top"
                            style={{ textAlign: block.align[c] ?? "left" }}
                          >
                            <Inlines nodes={cell} />
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          default:
            return null;
        }
      })}
    </>
  );
}

/** Agent-written Markdown rendered as React elements only; raw HTML stays text. */
export function Markdown({ source, className }: { source: string; className?: string }) {
  const blocks = useMemo(() => parseMarkdown(source), [source]);
  return (
    <div className={cn("space-y-4 text-[15px]", className)}>
      <Blocks blocks={blocks} />
    </div>
  );
}

export function Outline({ source }: { source: string }) {
  const headings = useMemo(
    () =>
      parseMarkdown(source).filter(
        (b): b is Extract<Block, { t: "heading" }> => b.t === "heading" && b.level <= 3,
      ),
    [source],
  );
  if (headings.length === 0) return null;
  return (
    <nav aria-label="Document outline" className="text-sm">
      <ul className="space-y-1">
        {headings.map((h) => (
          <li key={h.id} style={{ paddingLeft: (h.level - 1) * 12 }}>
            <a href={`#${h.id}`} className="text-muted-foreground hover:text-foreground">
              <Inlines nodes={h.content} />
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
