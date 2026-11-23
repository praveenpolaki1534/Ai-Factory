import { Check, Copy, ImageOff, Link2, ListTree } from "lucide-react";
import {
  createContext,
  Fragment,
  type MouseEvent,
  type ReactNode,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import {
  type Block,
  type HeadingBlock,
  headingsOf,
  type Inline,
  type ListItem,
  parseMarkdown,
  plainText,
  type QuoteKind,
  resolveLink,
  resolveWorkspacePath,
} from "@/features/architecture/markdown-parse";
import { cn } from "@/lib/utils";

export interface MarkdownProps {
  source: string;
  className?: string;
  /**
   * Workspace path of the document. Relative links and images resolve against it; without it,
   * relative links have nothing to point at and show as plain text.
   */
  docPath?: string;
  /** Open another workspace file from a relative link (the Files page opens it in the editor). */
  onOpenFile?: (path: string) => void;
  /** Address of a workspace file for opening in a new tab; defaults to `?open=<path>`. */
  fileHref?: (path: string) => string;
  /** URL that serves a workspace image safely, or null to show the image's alt text instead. */
  imageUrl?: (path: string) => string | null;
  /** Prefix for heading ids, so a document can't collide with ids already on the page. */
  idPrefix?: string;
  /** Show an "On this page" list for long documents: sticky beside the text when there is room. */
  toc?: boolean;
}

interface RenderContext {
  docPath: string | null;
  onOpenFile: ((path: string) => void) | null;
  fileHref: (path: string) => string;
  imageUrl: ((path: string) => string | null) | null;
  idPrefix: string;
  scrollTo: (id: string) => void;
}

function defaultFileHref(path: string): string {
  return `?open=${encodeURIComponent(path)}`;
}

const MarkdownContext = createContext<RenderContext>({
  docPath: null,
  onOpenFile: null,
  fileHref: defaultFileHref,
  imageUrl: null,
  idPrefix: "",
  scrollTo: () => undefined,
});

const LINK_CLASS =
  "font-medium text-accent underline decoration-accent/35 underline-offset-[3px] hover:decoration-accent";

/** The room left above a heading brought to the top. */
const HEADING_OFFSET = 16;

/**
 * Bring a heading to the top of the pane the document scrolls in, and of that pane only (the
 * page when the document has no pane of its own). `scrollIntoView` scrolled every ancestor that
 * can scroll, those that hide their overflow included: in the Code Editor's preview it scrolled
 * the editor's own frame, which pushed its toolbars out of sight and left an empty band below.
 */
function scrollToHeading(target: HTMLElement) {
  for (let box = target.parentElement; box; box = box.parentElement) {
    const { overflowY } = window.getComputedStyle(box);
    if ((overflowY === "auto" || overflowY === "scroll") && box.scrollHeight > box.clientHeight) {
      const top =
        target.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop;
      box.scrollTop = Math.max(0, top - HEADING_OFFSET);
      return;
    }
  }
  const top = target.getBoundingClientRect().top + window.scrollY;
  window.scrollTo(0, Math.max(0, top - HEADING_OFFSET));
}

/** Scroll to a heading in this document and put its anchor in the address bar. */
function useScrollTo(root: { current: HTMLElement | null }, idPrefix: string) {
  return (id: string) => {
    const target = document.getElementById(`${idPrefix}${id}`);
    if (!target || !root.current?.contains(target)) return;
    scrollToHeading(target);
    try {
      // Keep the router's own history state; only the fragment changes.
      window.history.replaceState(window.history.state, "", `#${idPrefix}${id}`);
    } catch {
      // Sandboxed frames may refuse history access; scrolling already happened.
    }
  };
}

function MdLink({ href, children }: { href: string; children: ReactNode }) {
  const ctx = useContext(MarkdownContext);
  const target = resolveLink(href, ctx.docPath);
  if (target === null) {
    // A relative link with no workspace file to resolve against: keep the words, drop the link.
    return (
      <span className="underline decoration-dotted underline-offset-[3px]" title={href}>
        {children}
      </span>
    );
  }
  if (target.kind === "external") {
    return (
      <a href={target.href} className={LINK_CLASS} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    );
  }
  if (target.kind === "anchor") {
    return (
      <a
        href={`#${ctx.idPrefix}${target.id}`}
        className={LINK_CLASS}
        onClick={(event) => {
          event.preventDefault();
          ctx.scrollTo(target.id);
        }}
      >
        {children}
      </a>
    );
  }
  const open = ctx.onOpenFile;
  if (!open) {
    return (
      <span className="font-mono text-[0.9em]" title={target.path}>
        {children}
      </span>
    );
  }
  return (
    <a
      href={ctx.fileHref(target.path)}
      className={LINK_CLASS}
      title={`Open ${target.path}`}
      onClick={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey) return; // let the browser open a tab
        event.preventDefault();
        open(target.path);
      }}
    >
      {children}
    </a>
  );
}

const IMAGE_EXT = /\.(png|jpe?g|gif|webp|avif|svg|bmp|ico)$/i;

function MdImage({ src, alt }: { src: string; alt: string }) {
  const ctx = useContext(MarkdownContext);
  const [failed, setFailed] = useState(false);
  // Only workspace images served by the platform load; remote images could track the reader.
  const local = !/^[a-z][a-z0-9+.-]*:/i.test(src) && ctx.docPath !== null;
  const path = local ? resolveWorkspacePath(ctx.docPath ?? "", src.replace(/[?#].*$/, "")) : null;
  const url = path && IMAGE_EXT.test(path) && ctx.imageUrl ? ctx.imageUrl(path) : null;
  if (url && !failed) {
    return (
      <img
        src={url}
        alt={alt}
        loading="lazy"
        referrerPolicy="no-referrer"
        className="inline-block h-auto max-w-full rounded-md align-middle"
        onError={() => {
          setFailed(true);
        }}
      />
    );
  }
  return (
    <span
      className="inline-flex max-w-full items-center gap-1.5 rounded-md border border-dashed border-border px-2 py-0.5 align-middle text-[0.9em] text-muted-foreground"
      title={src}
    >
      <ImageOff aria-hidden="true" className="size-3.5 shrink-0" />
      <span className="min-w-0">{alt || "Image"}</span>
    </span>
  );
}

function Inlines({ nodes }: { nodes: Inline[] }) {
  return (
    <>
      {nodes.map((node, i) => {
        switch (node.t) {
          case "text":
            return <Fragment key={i}>{node.v}</Fragment>;
          case "code":
            return (
              <code
                key={i}
                className="rounded-[0.3rem] border border-border/70 bg-muted px-[0.35em] py-[0.1em] font-mono text-[0.86em]"
              >
                {node.v}
              </code>
            );
          case "strong":
            return (
              <strong key={i} className="font-semibold text-foreground">
                <Inlines nodes={node.c} />
              </strong>
            );
          case "em":
            return (
              <em key={i}>
                <Inlines nodes={node.c} />
              </em>
            );
          case "del":
            return (
              <del key={i} className="text-muted-foreground">
                <Inlines nodes={node.c} />
              </del>
            );
          case "link":
            return (
              <MdLink key={i} href={node.href}>
                <Inlines nodes={node.c} />
              </MdLink>
            );
          case "image":
            return <MdImage key={i} src={node.src} alt={node.alt} />;
          case "br":
            return <br key={i} />;
          default:
            return null;
        }
      })}
    </>
  );
}

const HEADING_CLASS: Record<number, string> = {
  1: "mt-2 mb-5 text-[1.875rem] leading-tight font-semibold tracking-tight",
  2: "mt-10 mb-4 border-b border-border/70 pb-2 text-[1.45rem] leading-snug font-semibold tracking-tight",
  3: "mt-8 mb-3 text-[1.2rem] leading-snug font-semibold",
  4: "mt-6 mb-2 text-[1.05rem] font-semibold",
  5: "mt-5 mb-2 text-[0.95rem] font-semibold",
  6: "mt-5 mb-2 text-[0.8rem] font-semibold tracking-wide text-muted-foreground uppercase",
};

function Heading({ block }: { block: HeadingBlock }) {
  const ctx = useContext(MarkdownContext);
  const Tag = `h${String(block.level)}` as "h1";
  const id = `${ctx.idPrefix}${block.id}`;
  return (
    <Tag id={id} className={cn("group relative scroll-mt-4", HEADING_CLASS[block.level])}>
      <Inlines nodes={block.content} />
      <a
        href={`#${id}`}
        // A pointer convenience for copying a section link: hidden from the heading's spoken name
        // and the tab order (the contents list is the keyboard route to sections).
        aria-hidden="true"
        tabIndex={-1}
        title="Link to this section"
        className="ml-2 inline-flex size-6 translate-y-[-0.1em] items-center justify-center rounded align-middle text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 hover:text-accent pointer-coarse:opacity-60"
        onClick={(event: MouseEvent) => {
          event.preventDefault();
          ctx.scrollTo(block.id);
        }}
      >
        <Link2 aria-hidden="true" className="size-4" />
      </a>
    </Tag>
  );
}

function List({ block }: { block: Extract<Block, { t: "list" }> }) {
  const Tag = block.ordered ? "ol" : "ul";
  const tasks = block.items.some((item) => item.checked !== null);
  return (
    <Tag
      start={block.ordered && block.start !== 1 ? block.start : undefined}
      className={cn(
        "my-4 space-y-1.5 pl-6 marker:text-muted-foreground [&_&]:my-1.5",
        block.ordered ? "list-decimal" : "list-disc",
        tasks && "pl-1",
      )}
    >
      {block.items.map((item, i) => (
        <Item key={i} item={item} />
      ))}
    </Tag>
  );
}

function Item({ item }: { item: ListItem }) {
  const children =
    item.children.length > 0 ? (
      <div className="mt-1.5 [&>*:first-child]:mt-0 [&>*:last-child]:mb-0">
        <Blocks blocks={item.children} />
      </div>
    ) : null;
  if (item.checked !== null) {
    return (
      <li className="flex list-none items-start gap-2.5">
        <input
          type="checkbox"
          checked={item.checked}
          disabled
          readOnly
          aria-label={item.checked ? "Done" : "Not done"}
          className="mt-[0.3rem] size-4 shrink-0 accent-accent"
        />
        <div className={cn("min-w-0", item.checked && "text-muted-foreground")}>
          <Inlines nodes={item.content} />
          {children}
        </div>
      </li>
    );
  }
  return (
    <li className="pl-1">
      <Inlines nodes={item.content} />
      {children}
    </li>
  );
}

function CodeBlock({ lang, text }: { lang: string | null; text: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return undefined;
    const timer = window.setTimeout(() => {
      setCopied(false);
    }, 1800);
    return () => {
      window.clearTimeout(timer);
    };
  }, [copied]);
  const copy = () => {
    try {
      void navigator.clipboard.writeText(text).then(
        () => {
          setCopied(true);
        },
        () => undefined,
      );
    } catch {
      // No clipboard (insecure context): the text stays selectable.
    }
  };
  return (
    <figure className="my-5 overflow-hidden [contain:inline-size] rounded-lg border border-ide-border bg-ide-bg text-ide-foreground">
      <figcaption className="flex items-center justify-between gap-2 border-b border-ide-border bg-ide-panel py-1 pr-1 pl-3 text-xs text-ide-muted">
        <span className="font-mono">{lang ?? "text"}</span>
        <button
          type="button"
          onClick={copy}
          aria-label="Copy code"
          className="inline-flex h-8 items-center gap-1.5 rounded-md px-2 hover:bg-ide-raised hover:text-ide-foreground max-sm:h-10 pointer-coarse:h-10"
        >
          {copied ? (
            <Check aria-hidden="true" className="size-3.5" />
          ) : (
            <Copy aria-hidden="true" className="size-3.5" />
          )}
          <span aria-hidden="true">{copied ? "Copied" : "Copy"}</span>
        </button>
        <span role="status" className="sr-only">
          {copied ? "Code copied" : ""}
        </span>
      </figcaption>
      <pre
        className="ide-scroll overflow-x-auto p-4 font-mono text-[13px] leading-6 [overflow-wrap:normal]"
        aria-label={lang ? `${lang} code` : "Code"}
        tabIndex={0}
      >
        <code>{text}</code>
      </pre>
    </figure>
  );
}

const QUOTE_KIND: Record<QuoteKind, { label: string; className: string }> = {
  note: { label: "Note", className: "border-accent bg-accent-soft/50" },
  tip: { label: "Tip", className: "border-success-fill bg-success-fill/8" },
  important: { label: "Important", className: "border-primary bg-muted/60" },
  warning: { label: "Warning", className: "border-warning-fill bg-warning-fill/10" },
  caution: { label: "Caution", className: "border-danger-fill bg-danger-fill/8" },
};

function Quote({ block }: { block: Extract<Block, { t: "quote" }> }) {
  const kind = block.kind ? QUOTE_KIND[block.kind] : null;
  return (
    <blockquote
      className={cn(
        "my-5 rounded-r-md border-l-4 py-3 pr-4 pl-4",
        kind ? kind.className : "border-border bg-muted/40 text-muted-foreground",
      )}
    >
      {kind ? <p className="mb-1 text-sm font-semibold">{kind.label}</p> : null}
      <div className="[&>*:first-child]:mt-0 [&>*:last-child]:mb-0">
        <Blocks blocks={block.blocks} />
      </div>
    </blockquote>
  );
}

function Table({ block }: { block: Extract<Block, { t: "table" }> }) {
  return (
    // The box scrolls sideways on narrow screens; the page itself never does. Inline-size
    // containment keeps a wide table from widening the grid or flex column around the document.
    <div
      role="region"
      aria-label="Table"
      tabIndex={0}
      className="my-5 max-w-full overflow-x-auto rounded-lg [contain:inline-size] border border-border"
    >
      <table className="w-full border-collapse text-sm [overflow-wrap:normal]">
        <thead className="bg-muted/70">
          <tr>
            {block.header.map((cell, c) => (
              <th
                key={c}
                scope="col"
                className="min-w-[7rem] border-b border-border px-3 py-2 text-left font-semibold"
                style={{ textAlign: block.align[c] ?? "left" }}
              >
                <Inlines nodes={cell} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {block.rows.map((row, r) => (
            <tr key={r} className="border-b border-border last:border-0 even:bg-muted/30">
              {row.map((cell, c) => (
                <td
                  key={c}
                  className="min-w-[7rem] px-3 py-2 align-top leading-6"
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
}

function Blocks({ blocks }: { blocks: Block[] }) {
  return (
    <>
      {blocks.map((block, i) => {
        switch (block.t) {
          case "heading":
            return <Heading key={i} block={block} />;
          case "paragraph":
            return (
              <p key={i} className="my-4">
                <Inlines nodes={block.content} />
              </p>
            );
          case "code":
            return <CodeBlock key={i} lang={block.lang} text={block.text} />;
          case "list":
            return <List key={i} block={block} />;
          case "quote":
            return <Quote key={i} block={block} />;
          case "rule":
            return <hr key={i} className="my-8 border-0 border-t border-border/70" />;
          case "table":
            return <Table key={i} block={block} />;
          default:
            return null;
        }
      })}
    </>
  );
}

/** Headings worth listing in a contents box: the sections and subsections. */
function contentsOf(blocks: Block[]): HeadingBlock[] {
  return headingsOf(blocks).filter((h) => h.level === 2 || h.level === 3);
}

/** A long document gets a contents list; a short one reads fine without. */
const TOC_MIN_HEADINGS = 3;

function Contents({ headings, compact }: { headings: HeadingBlock[]; compact: boolean }) {
  const ctx = useContext(MarkdownContext);
  return (
    <ul className={cn("space-y-0.5 text-sm", compact && "mt-2")}>
      {headings.map((h) => (
        <li key={h.id} className={h.level === 3 ? "pl-3" : undefined}>
          <a
            href={`#${ctx.idPrefix}${h.id}`}
            className="block rounded px-2 py-1.5 leading-snug text-muted-foreground hover:bg-muted hover:text-foreground max-sm:py-2.5 pointer-coarse:py-2.5"
            onClick={(event) => {
              event.preventDefault();
              ctx.scrollTo(h.id);
            }}
          >
            {plainText(h.content) || "Untitled section"}
          </a>
        </li>
      ))}
    </ul>
  );
}

/** Agent-written Markdown rendered as React elements only; raw HTML stays text. */
export function Markdown({
  source,
  className,
  docPath,
  onOpenFile,
  fileHref,
  imageUrl,
  idPrefix = "",
  toc = false,
}: MarkdownProps) {
  const blocks = useMemo(() => parseMarkdown(source), [source]);
  const root = useRef<HTMLDivElement>(null);
  const scrollTo = useScrollTo(root, idPrefix);
  const context: RenderContext = {
    docPath: docPath ?? null,
    onOpenFile: onOpenFile ?? null,
    fileHref: fileHref ?? defaultFileHref,
    imageUrl: imageUrl ?? null,
    idPrefix,
    scrollTo,
  };
  const headings = toc ? contentsOf(blocks) : [];
  const showContents = headings.length >= TOC_MIN_HEADINGS;

  const prose = (
    <div
      className={cn(
        "max-w-[72ch] min-w-0 text-[15px] leading-[1.7] text-foreground [overflow-wrap:break-word] [&>*:first-child]:mt-0 [&>*:last-child]:mb-0",
        className,
      )}
    >
      <Blocks blocks={blocks} />
    </div>
  );

  return (
    <MarkdownContext.Provider value={context}>
      <div ref={root} className={showContents ? "@container" : undefined}>
        {showContents ? (
          <div className="@3xl:grid @3xl:grid-cols-[minmax(0,1fr)_13rem] @3xl:gap-10">
            <div className="min-w-0">
              <details className="group mb-6 max-w-[72ch] rounded-lg border border-border bg-muted/30 px-3 py-2 @3xl:hidden">
                <summary className="flex min-h-9 cursor-pointer items-center gap-2 text-sm font-medium select-none">
                  <ListTree aria-hidden="true" className="size-4 text-muted-foreground" />
                  On this page
                  <span className="text-xs font-normal text-muted-foreground">
                    {headings.length} sections
                  </span>
                </summary>
                <nav aria-label="Contents">
                  <Contents headings={headings} compact />
                </nav>
              </details>
              {prose}
            </div>
            <nav
              aria-label="On this page"
              className="sticky top-4 hidden max-h-[calc(100vh-6rem)] self-start overflow-y-auto @3xl:block"
            >
              <p className="mb-2 px-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                On this page
              </p>
              <Contents headings={headings} compact={false} />
            </nav>
          </div>
        ) : (
          prose
        )}
      </div>
    </MarkdownContext.Provider>
  );
}

/** A document's sections and subsections as a list of links (pages with their own side column). */
export function Outline({ source, idPrefix = "" }: { source: string; idPrefix?: string }) {
  const headings = useMemo(
    () => headingsOf(parseMarkdown(source)).filter((h) => h.level <= 3),
    [source],
  );
  if (headings.length === 0) return null;
  return (
    <nav aria-label="Document outline" className="text-sm">
      <ul className="space-y-0.5">
        {headings.map((h) => (
          <li key={h.id} style={{ paddingLeft: (h.level - 1) * 12 }}>
            <a
              href={`#${idPrefix}${h.id}`}
              className="block rounded px-1.5 py-1 text-muted-foreground hover:bg-muted hover:text-foreground"
              onClick={(event) => {
                const target = document.getElementById(`${idPrefix}${h.id}`);
                if (!target) return;
                event.preventDefault();
                scrollToHeading(target);
              }}
            >
              {plainText(h.content) || "Untitled section"}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
