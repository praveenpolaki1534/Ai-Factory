import { useQueries } from "@tanstack/react-query";
import {
  ChevronDown,
  ChevronRight,
  File,
  Folder,
  FolderOpen,
  Loader2,
  Sparkles,
} from "lucide-react";
import {
  type KeyboardEvent,
  type UIEvent,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import type { FileEntry } from "@/api/contract";
import type { AgentMark, AgentMarks } from "@/features/files/agent-marks";
import { markLabel } from "@/features/files/agent-marks";
import { baseName, parentPath } from "@/features/files/paths";
import { treeQuery } from "@/features/files/queries";
import type { Served } from "@/features/files/served";
import { roleInfo } from "@/features/execution/roles";
import { cn } from "@/lib/utils";

const ROW_HEIGHT = 26;
const OVERSCAN = 12;
/** Rendered when the container has not been measured yet (first paint, tests). */
const UNMEASURED_ROWS = 80;

type Row =
  | { kind: "entry"; key: string; depth: number; entry: FileEntry }
  | { kind: "loading"; key: string; depth: number }
  | { kind: "error"; key: string; depth: number; message: string }
  | { kind: "note"; key: string; depth: number; message: string };

function byTypeThenName(a: FileEntry, b: FileEntry): number {
  if (a.type !== b.type) return a.type === "dir" ? -1 : 1;
  return baseName(a.path).localeCompare(baseName(b.path), undefined, {
    sensitivity: "base",
    numeric: true,
  });
}

interface FileTreeProps {
  projectId: string;
  gitRef: string;
  served: Served;
  selectedPath: string | null;
  onOpen: (path: string) => void;
  marks: AgentMarks;
}

export function FileTree({
  projectId,
  gitRef,
  served,
  selectedPath,
  onOpen,
  marks,
}: FileTreeProps) {
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set([""]));
  const [focused, setFocused] = useState<string | null>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [height, setHeight] = useState(0);
  const container = useRef<HTMLDivElement>(null);
  const rowRefs = useRef(new Map<string, HTMLDivElement>());
  const keyboardMove = useRef(false);

  const dirs = useMemo(() => [...expanded], [expanded]);
  const results = useQueries({
    queries: dirs.map((dir) => treeQuery(projectId, gitRef, dir, served)),
  });

  const rows = useMemo(() => {
    const byDir = new Map(dirs.map((dir, i) => [dir, results[i]]));
    const out: Row[] = [];
    const walk = (dir: string, depth: number) => {
      const result = byDir.get(dir);
      if (!result) return;
      if (result.isPending) {
        out.push({ kind: "loading", key: `${dir}:loading`, depth });
        return;
      }
      if (result.isError) {
        out.push({ kind: "error", key: `${dir}:error`, depth, message: result.error.message });
        return;
      }
      const entries = [...result.data.entries].sort(byTypeThenName);
      if (entries.length === 0 && dir === "") {
        out.push({ kind: "note", key: "empty", depth, message: "No files at this ref yet." });
      }
      for (const entry of entries) {
        out.push({ kind: "entry", key: entry.path, depth, entry });
        if (entry.type === "dir" && expanded.has(entry.path)) walk(entry.path, depth + 1);
      }
      if (result.data.truncated) {
        out.push({
          kind: "note",
          key: `${dir}:truncated`,
          depth,
          message: "Listing truncated; use search to find more.",
        });
      }
    };
    walk("", 0);
    return out;
  }, [dirs, results, expanded]);

  const entryRows = rows.filter((r): r is Extract<Row, { kind: "entry" }> => r.kind === "entry");
  const focusPath = focused ?? selectedPath ?? entryRows[0]?.key ?? null;

  // Measure the scroll container for windowing.
  useLayoutEffect(() => {
    const node = container.current;
    if (!node || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setHeight(entry.contentRect.height);
    });
    observer.observe(node);
    return () => {
      observer.disconnect();
    };
  }, []);

  // After a keyboard move, keep the focused row visible and focused.
  useEffect(() => {
    if (!keyboardMove.current || !focusPath) return;
    keyboardMove.current = false;
    const index = rows.findIndex((r) => r.key === focusPath);
    const node = container.current;
    if (node && index >= 0) {
      const top = index * ROW_HEIGHT;
      if (top < node.scrollTop) node.scrollTop = top;
      else if (top + ROW_HEIGHT > node.scrollTop + node.clientHeight)
        node.scrollTop = top + ROW_HEIGHT - node.clientHeight;
    }
    rowRefs.current.get(focusPath)?.focus();
  }, [focusPath, rows]);

  const toggle = (path: string, open?: boolean) => {
    setExpanded((current) => {
      const next = new Set(current);
      const willOpen = open ?? !next.has(path);
      if (willOpen) next.add(path);
      else next.delete(path);
      return next;
    });
  };

  const move = (path: string | undefined) => {
    if (!path) return;
    keyboardMove.current = true;
    setFocused(path);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const index = entryRows.findIndex((r) => r.key === focusPath);
    const row = entryRows[index];
    switch (event.key) {
      case "ArrowDown":
        move(entryRows[Math.min(entryRows.length - 1, index + 1)]?.key);
        break;
      case "ArrowUp":
        move(entryRows[Math.max(0, index - 1)]?.key);
        break;
      case "Home":
        move(entryRows[0]?.key);
        break;
      case "End":
        move(entryRows[entryRows.length - 1]?.key);
        break;
      case "ArrowRight":
        if (row?.entry.type === "dir") {
          if (expanded.has(row.key))
            move(
              entryRows[index + 1]?.depth === row.depth + 1 ? entryRows[index + 1]?.key : undefined,
            );
          else toggle(row.key, true);
        }
        break;
      case "ArrowLeft":
        if (row?.entry.type === "dir" && expanded.has(row.key)) toggle(row.key, false);
        else if (row) move(parentPath(row.key) || undefined);
        break;
      case "Enter":
      case " ":
        if (!row) return;
        if (row.entry.type === "dir") toggle(row.key);
        else onOpen(row.key);
        break;
      default:
        return;
    }
    event.preventDefault();
  };

  const onScroll = (event: UIEvent<HTMLDivElement>) => {
    setScrollTop(event.currentTarget.scrollTop);
  };

  const measured = height > 0;
  const start = measured ? Math.max(0, Math.floor(scrollTop / ROW_HEIGHT) - OVERSCAN) : 0;
  const end = measured
    ? Math.min(rows.length, Math.ceil((scrollTop + height) / ROW_HEIGHT) + OVERSCAN)
    : Math.min(rows.length, UNMEASURED_ROWS);
  const visible = rows.slice(start, end);

  return (
    <div
      ref={container}
      role="tree"
      aria-label="Project files"
      onKeyDown={onKeyDown}
      onScroll={onScroll}
      className="ide-scroll relative min-h-0 flex-1 overflow-auto py-1 text-[13px]"
    >
      <div style={{ height: rows.length * ROW_HEIGHT }} className="relative">
        {visible.map((row, i) => {
          const top = (start + i) * ROW_HEIGHT;
          const indent = 8 + row.depth * 14;
          if (row.kind !== "entry") {
            return (
              <div
                key={row.key}
                style={{ top, height: ROW_HEIGHT, paddingLeft: indent + 18 }}
                className={cn(
                  "absolute inset-x-0 flex items-center gap-2 text-xs",
                  row.kind === "error" ? "text-[#fca5a5]" : "text-ide-muted",
                )}
              >
                {row.kind === "loading" ? (
                  <Loader2 aria-hidden="true" className="size-3.5 animate-spin" />
                ) : null}
                {row.kind === "loading" ? "Loading…" : row.message}
              </div>
            );
          }
          const { entry } = row;
          const isDir = entry.type === "dir";
          const open = isDir && expanded.has(entry.path);
          const mark = isDir ? marks.dir(entry.path) : marks.file(entry.path);
          const selected = !isDir && entry.path === selectedPath;
          return (
            <div
              key={row.key}
              ref={(node) => {
                if (node) rowRefs.current.set(row.key, node);
                else rowRefs.current.delete(row.key);
              }}
              role="treeitem"
              aria-level={row.depth + 1}
              aria-expanded={isDir ? open : undefined}
              aria-selected={selected}
              tabIndex={row.key === focusPath ? 0 : -1}
              title={entry.path}
              style={{ top, height: ROW_HEIGHT, paddingLeft: indent }}
              onClick={() => {
                setFocused(row.key);
                if (isDir) toggle(entry.path);
                else onOpen(entry.path);
              }}
              className={cn(
                "absolute inset-x-0 flex cursor-pointer items-center gap-1.5 pr-2 outline-none select-none hover:bg-ide-raised focus-visible:ring-1 focus-visible:ring-ide-accent focus-visible:ring-inset",
                selected && "bg-ide-raised text-white",
                entry.flags?.deleted && "text-ide-muted line-through",
              )}
            >
              {isDir ? (
                open ? (
                  <ChevronDown aria-hidden="true" className="size-3.5 shrink-0 text-ide-muted" />
                ) : (
                  <ChevronRight aria-hidden="true" className="size-3.5 shrink-0 text-ide-muted" />
                )
              ) : (
                <span className="w-3.5 shrink-0" />
              )}
              {isDir ? (
                open ? (
                  <FolderOpen aria-hidden="true" className="size-4 shrink-0 text-[#7fb0ff]" />
                ) : (
                  <Folder aria-hidden="true" className="size-4 shrink-0 text-[#7fb0ff]" />
                )
              ) : (
                <File aria-hidden="true" className="size-4 shrink-0 text-ide-muted" />
              )}
              <span className="min-w-0 flex-1 truncate">{baseName(entry.path)}</span>
              {entry.flags ? <Flags flags={entry.flags} /> : null}
              {mark ? <MarkDot mark={mark} /> : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function Flags({ flags }: { flags: NonNullable<FileEntry["flags"]> }) {
  return (
    <span className="flex shrink-0 items-center gap-1 font-mono text-[11px]">
      {flags.generated ? (
        <span title="Generated by agents">
          <Sparkles aria-hidden="true" className="size-3 text-[#7fb0ff]" />
          <span className="sr-only">generated</span>
        </span>
      ) : null}
      {flags.added ? (
        <span title="Added" className="text-[#6ee7a0]">
          A<span className="sr-only">dded</span>
        </span>
      ) : null}
      {flags.modified ? (
        <span title="Modified" className="text-[#fcd34d]">
          M<span className="sr-only">odified</span>
        </span>
      ) : null}
      {flags.deleted ? (
        <span title="Deleted" className="text-[#fca5a5]">
          D<span className="sr-only">eleted</span>
        </span>
      ) : null}
    </span>
  );
}

export function MarkDot({ mark }: { mark: AgentMark }) {
  const info = roleInfo(mark.role);
  const label = `${info.name}: ${markLabel(mark.kind).toLowerCase()}`;
  return (
    <span
      title={mark.summary ? `${label}. ${mark.summary}` : label}
      className="relative flex size-2.5 shrink-0"
    >
      {mark.kind === "editing" ? (
        <span
          aria-hidden="true"
          className="absolute inset-0 rounded-full opacity-60 motion-safe:animate-ping"
          style={{ backgroundColor: info.accent }}
        />
      ) : null}
      <span
        aria-hidden="true"
        className={cn(
          "relative size-2.5 rounded-full",
          mark.kind === "assigned" && "ring-1 ring-white/40",
        )}
        style={{
          backgroundColor: mark.kind === "assigned" ? "transparent" : info.accent,
          borderColor: info.accent,
          borderWidth: 2,
        }}
      />
      <span className="sr-only">{label}</span>
    </span>
  );
}
