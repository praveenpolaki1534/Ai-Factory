import { ArrowLeft, Download, FileDiff, FolderTree, GitCompare, Search, X } from "lucide-react";
import { lazy, type ReactNode, Suspense, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { ApiProblem } from "@/api/http";
import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton } from "@/components/status";
import { Tabs } from "@/components/ui/tabs";
import { roleInfo } from "@/features/execution/roles";
import { useRuns } from "@/features/execution/queries";
import { type AgentMark, markLabel, useAgentMarks } from "@/features/files/agent-marks";
import { DiffFileView } from "@/features/files/DiffView";
import { FileTree, MarkDot } from "@/features/files/FileTree";
import { MarkdownPreview, MarkdownViewToggle } from "@/features/files/MarkdownPreview";
import {
  isMarkdownPath,
  type MarkdownView,
  readMarkdownView,
  storeMarkdownView,
} from "@/features/files/markdown-view";
import { baseName, languageFor } from "@/features/files/paths";
import {
  type DiffRequest,
  EMPTY_REF,
  FILE_OPS,
  rawFileUrl,
  type SearchMode,
  useFileContent,
  useFileDiff,
  useFileSearch,
  useFileStatus,
} from "@/features/files/queries";
import { type Served, useServed } from "@/features/files/served";
import { useVersions } from "@/features/versions/queries";
import { formatRelative, shortId } from "@/lib/format";
import { useMediaQuery } from "@/lib/media";
import { cn } from "@/lib/utils";

const CodeEditor = lazy(() => import("@/features/files/CodeEditor"));

type SidePanel = "explorer" | "search" | "changes";

interface OpenFile {
  path: string;
  line: number | null;
}

function initialFiles(params: URLSearchParams): OpenFile[] {
  const path = params.get("open");
  if (!path) return [];
  const line = Number(params.get("line"));
  return [{ path, line: Number.isInteger(line) && line > 0 ? line : null }];
}

/** Project files: explorer, read-only code viewer, search, diffs and live agent activity (FR-UI-05). */
export function FilesPage() {
  const { projectId = "" } = useParams();
  const [params] = useSearchParams();
  const tree = useServed(FILE_OPS.tree);
  const content = useServed(FILE_OPS.content);
  const search = useServed(FILE_OPS.search);
  const diff = useServed(FILE_OPS.diff);
  const status = useServed(FILE_OPS.status);
  const marks = useAgentMarks();

  const [gitRef, setGitRef] = useState(() => params.get("ref") ?? "head");
  const [panel, setPanel] = useState<SidePanel>("explorer");
  const [open, setOpen] = useState<OpenFile[]>(() => initialFiles(params));
  const [active, setActive] = useState<string | null>(() => params.get("open"));
  const [compare, setCompare] = useState<DiffRequest | null>(() => {
    const from = params.get("compare");
    const path = params.get("open");
    return from && path ? { from, to: params.get("ref") ?? "head", path } : null;
  });
  const [mobilePane, setMobilePane] = useState<"side" | "main">(() =>
    params.get("open") ? "main" : "side",
  );

  const openFile = (path: string, line: number | null = null) => {
    setOpen((files) => {
      const existing = files.find((f) => f.path === path);
      if (existing) return files.map((f) => (f.path === path ? { path, line } : f));
      return [...files, { path, line }].slice(-12);
    });
    setActive(path);
    setCompare(null);
    setMobilePane("main");
  };

  const openDiff = (path: string | null, from: string) => {
    if (path) {
      setOpen((files) =>
        files.some((f) => f.path === path) ? files : [...files, { path, line: null }].slice(-12),
      );
      setActive(path);
    }
    setCompare({ from, to: gitRef, path });
    setMobilePane("main");
  };

  const closeFile = (path: string) => {
    const index = open.findIndex((f) => f.path === path);
    const rest = open.filter((f) => f.path !== path);
    setOpen(rest);
    if (active === path) {
      setActive(rest[Math.min(index, rest.length - 1)]?.path ?? null);
      setCompare(null);
    }
  };

  if (tree === "missing") {
    return (
      <IdeSurface>
        <div className="flex flex-1 flex-col items-center justify-center gap-6 overflow-y-auto p-6">
          <div className="w-full max-w-xl rounded-lg bg-card text-card-foreground">
            <WaitingOnBackend
              operation={FILE_OPS.tree}
              feature="The project file explorer"
              phase="P3"
            />
          </div>
          <div className="w-full max-w-xl">
            <AgentActivity marks={marks.recent} onOpen={null} />
          </div>
        </div>
      </IdeSurface>
    );
  }

  const activeFile = open.find((f) => f.path === active) ?? null;

  return (
    <IdeSurface>
      <aside
        aria-label="Files"
        className={cn(
          "flex min-h-0 w-full flex-col border-r border-ide-border bg-ide-panel md:w-60 md:shrink-0 xl:w-72",
          mobilePane === "main" && "hidden md:flex",
        )}
      >
        <div className="flex items-center gap-2 border-b border-ide-border px-3 py-2">
          <RefSelect projectId={projectId} value={gitRef} onChange={setGitRef} />
        </div>
        <Tabs
          tone="ide"
          label="File panels"
          idPrefix="files-side"
          fit
          value={panel}
          onChange={setPanel}
          className="px-1"
          items={[
            {
              id: "explorer",
              label: (
                <>
                  <FolderTree aria-hidden="true" className="size-3.5" /> Explorer
                </>
              ),
            },
            {
              id: "search",
              label: (
                <>
                  <Search aria-hidden="true" className="size-3.5" /> Search
                </>
              ),
            },
            {
              id: "changes",
              label: (
                <>
                  <FileDiff aria-hidden="true" className="size-3.5" /> Changes
                </>
              ),
            },
          ]}
        />
        <div
          id={`files-side-panel-${panel}`}
          role="tabpanel"
          aria-labelledby={`files-side-tab-${panel}`}
          className="flex min-h-0 flex-1 flex-col"
        >
          {panel === "explorer" ? (
            <FileTree
              projectId={projectId}
              gitRef={gitRef}
              served={tree}
              selectedPath={active}
              onOpen={(path) => {
                openFile(path);
              }}
              marks={marks}
            />
          ) : panel === "search" ? (
            <SearchPanel projectId={projectId} gitRef={gitRef} served={search} onOpen={openFile} />
          ) : (
            <ChangesPanel
              projectId={projectId}
              gitRef={gitRef}
              served={status}
              diffServed={diff}
              onOpen={(path, base) => {
                openDiff(path, base);
              }}
            />
          )}
        </div>
        <div className="max-h-56 shrink-0 overflow-y-auto border-t border-ide-border">
          <AgentActivity marks={marks.recent} onOpen={openFile} />
        </div>
      </aside>

      <section
        aria-label="Editor"
        className={cn(
          "flex min-h-0 min-w-0 flex-1 flex-col",
          mobilePane === "side" && "hidden md:flex",
        )}
      >
        <div className="flex h-9 shrink-0 items-stretch border-b border-ide-border bg-ide-panel max-sm:h-11 pointer-coarse:h-11">
          <button
            type="button"
            className="flex min-w-10 items-center justify-center px-2 text-ide-muted hover:text-ide-foreground md:hidden"
            aria-label="Back to files"
            onClick={() => {
              setMobilePane("side");
            }}
          >
            <ArrowLeft aria-hidden="true" className="size-4" />
          </button>
          <div
            role="tablist"
            aria-label="Open files"
            className="ide-scroll flex min-w-0 flex-1 overflow-x-auto"
          >
            {open.map((file) => {
              const selected = file.path === active;
              return (
                <div
                  key={file.path}
                  className={cn(
                    "group flex shrink-0 items-center border-r border-ide-border text-[13px]",
                    selected ? "bg-ide-bg text-white" : "text-ide-muted hover:text-ide-foreground",
                  )}
                >
                  <button
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    title={file.path}
                    className="flex h-full items-center gap-2 pr-1 pl-3"
                    onClick={() => {
                      setActive(file.path);
                      setCompare(null);
                    }}
                  >
                    {baseName(file.path)}
                    {(() => {
                      const mark = marks.file(file.path);
                      return mark && mark.kind !== "edited" ? <MarkDot mark={mark} /> : null;
                    })()}
                  </button>
                  <button
                    type="button"
                    aria-label={`Close ${file.path}`}
                    className="mr-1 rounded p-0.5 opacity-70 hover:bg-ide-raised hover:opacity-100 max-sm:p-2.5 pointer-coarse:p-2.5"
                    onClick={() => {
                      closeFile(file.path);
                    }}
                  >
                    <X aria-hidden="true" className="size-3.5" />
                  </button>
                </div>
              );
            })}
          </div>
        </div>

        {activeFile ? (
          <FileView
            key={`${gitRef}:${activeFile.path}`}
            projectId={projectId}
            gitRef={gitRef}
            file={activeFile}
            contentServed={content}
            diffServed={diff}
            compare={compare?.path === activeFile.path ? compare : null}
            onCompare={(from) => {
              openDiff(activeFile.path, from);
            }}
            onCloseCompare={() => {
              setCompare(null);
            }}
            onOpenFile={(path) => {
              openFile(path);
            }}
            mark={marks.file(activeFile.path)}
          />
        ) : compare ? (
          <DiffPanel
            projectId={projectId}
            request={compare}
            served={diff}
            onClose={() => {
              setCompare(null);
            }}
          />
        ) : (
          <div className="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center text-sm text-ide-muted">
            <p className="text-ide-foreground">Pick a file to view its code</p>
            <p>
              Files are read-only here. Agents change them through their tasks, and every change is
              committed.
            </p>
          </div>
        )}

        <footer className="flex h-6 shrink-0 items-center gap-4 border-t border-ide-border bg-ide-panel px-3 text-[11px] text-ide-muted">
          <span>Read-only</span>
          <span>Ref {gitRef}</span>
          {activeFile ? <span>{languageFor(activeFile.path)}</span> : null}
        </footer>
      </section>
    </IdeSurface>
  );
}

function IdeSurface({ children }: { children: ReactNode }) {
  return <div className="flex min-h-0 flex-1 bg-ide-bg text-ide-foreground">{children}</div>;
}

const ideSelect =
  "h-8 w-full rounded-md border border-ide-border bg-ide-bg px-2 text-[13px] text-ide-foreground outline-none focus-visible:ring-1 focus-visible:ring-ide-accent max-sm:h-10 max-sm:text-base pointer-coarse:h-10";

/** Compact IDE header buttons; 40px tall on phones and touch screens. */
const ideButton =
  "inline-flex h-7 items-center gap-1.5 rounded-md border border-ide-border px-2 hover:bg-ide-raised max-sm:h-10 max-sm:px-3 pointer-coarse:h-10";

/** head, baseline, checkpoints and run branches (13 §2.15 ref grammar). */
function RefSelect({
  projectId,
  value,
  onChange,
}: {
  projectId: string;
  value: string;
  onChange: (ref: string) => void;
}) {
  const runs = useRuns(projectId);
  const versions = useVersions(projectId);
  return (
    <label className="flex w-full items-center gap-2 text-xs text-ide-muted">
      <span className="shrink-0">Ref</span>
      <select
        aria-label="Git ref"
        className={ideSelect}
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
        }}
      >
        <RefOptions
          runs={runs.data?.items ?? []}
          versions={versions.query.data ?? []}
          current={value}
        />
      </select>
    </label>
  );
}

function RefOptions({
  runs,
  versions,
  current,
  exclude,
  withEmpty = false,
}: {
  runs: { run_no: number; kind: string }[];
  versions: { version_no: number; label: string | null }[];
  current: string;
  exclude?: string;
  /** Offer "nothing" as what to compare with (every file is then an addition). */
  withEmpty?: boolean;
}) {
  const options: { value: string; label: string }[] = [
    { value: "head", label: "head (main)" },
    { value: "baseline", label: "baseline" },
    ...(withEmpty ? [{ value: EMPTY_REF, label: "nothing (all files)" }] : []),
    ...versions.map((v) => ({
      value: `v${String(v.version_no)}`,
      label: `v${String(v.version_no)}${v.label ? ` ${v.label}` : ""}`,
    })),
    ...runs.map((r) => ({
      value: `run:${String(r.run_no)}`,
      label: `run #${String(r.run_no)} (${r.kind})`,
    })),
  ];
  if (!options.some((o) => o.value === current)) options.push({ value: current, label: current });
  return (
    <>
      {options
        .filter((o) => o.value !== exclude)
        .map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
    </>
  );
}

interface FileViewProps {
  projectId: string;
  gitRef: string;
  file: OpenFile;
  contentServed: Served;
  diffServed: Served;
  compare: DiffRequest | null;
  onCompare: (from: string) => void;
  onCloseCompare: () => void;
  /** Open another workspace file (relative links in a Markdown preview). */
  onOpenFile: (path: string) => void;
  mark: AgentMark | null;
}

function FileView({
  projectId,
  gitRef,
  file,
  contentServed,
  diffServed,
  compare,
  onCompare,
  onCloseCompare,
  onOpenFile,
  mark,
}: FileViewProps) {
  const content = useFileContent(projectId, gitRef, file.path, contentServed);
  const runs = useRuns(projectId);
  const versions = useVersions(projectId);
  const [compareFrom, setCompareFrom] = useState(gitRef === "baseline" ? "head" : "baseline");
  const markdown = isMarkdownPath(file.path);
  const wide = useMediaQuery("(min-width: 1280px)");
  const [preferred, setPreferred] = useState<MarkdownView>(readMarkdownView);
  // A search hit or a link to a line shows the source, where the line can be highlighted.
  const [lineShown, setLineShown] = useState(file.line);
  const [sourceForLine, setSourceForLine] = useState(file.line !== null);
  if (lineShown !== file.line) {
    setLineShown(file.line);
    if (file.line !== null) setSourceForLine(true);
  }
  const view: MarkdownView = !markdown
    ? "source"
    : sourceForLine
      ? "source"
      : preferred === "split" && !wide
        ? "preview"
        : preferred;
  const chooseView = (next: MarkdownView) => {
    setPreferred(next);
    setSourceForLine(false);
    storeMarkdownView(next);
  };
  const showText = (text: string) => {
    const editor = (
      <Suspense fallback={<p className="p-4 text-sm text-ide-muted">Loading the code viewer…</p>}>
        <CodeEditor
          modelKey={`${gitRef}:${file.path}`}
          path={file.path}
          content={text}
          language={languageFor(file.path, content.data?.language)}
          line={file.line}
        />
      </Suspense>
    );
    const preview = (
      <MarkdownPreview
        projectId={projectId}
        gitRef={gitRef}
        path={file.path}
        content={text}
        onOpenFile={onOpenFile}
      />
    );
    if (view === "preview") return preview;
    if (view === "split") {
      return (
        <div className="flex min-h-0 flex-1">
          <div className="min-h-0 min-w-0 flex-1 border-r border-ide-border">{editor}</div>
          {preview}
        </div>
      );
    }
    return <div className="min-h-0 flex-1">{editor}</div>;
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-ide-border px-3 py-2 text-xs">
        <span className="min-w-0 truncate font-mono text-ide-foreground" title={file.path}>
          {file.path}
        </span>
        {mark ? <AgentNote mark={mark} /> : null}
        <div className="ml-auto flex flex-wrap items-center justify-end gap-2">
          {markdown && !compare && contentServed !== "missing" ? (
            <MarkdownViewToggle value={view} onChange={chooseView} allowSplit={wide} />
          ) : null}
          {compare ? (
            <button type="button" onClick={onCloseCompare} className={ideButton}>
              <X aria-hidden="true" className="size-3.5" /> Close diff
            </button>
          ) : diffServed === "missing" ? (
            <span className="text-ide-muted" title={`Waiting on backend: ${FILE_OPS.diff}`}>
              Diffs arrive in P4
            </span>
          ) : (
            <form
              className="flex items-center gap-1.5"
              onSubmit={(event) => {
                event.preventDefault();
                onCompare(compareFrom);
              }}
            >
              <label className="sr-only" htmlFor="compare-from">
                Compare with
              </label>
              <select
                id="compare-from"
                className={cn(ideSelect, "h-7 w-36 max-sm:h-10 pointer-coarse:h-10")}
                value={compareFrom}
                onChange={(e) => {
                  setCompareFrom(e.target.value);
                }}
              >
                <RefOptions
                  runs={runs.data?.items ?? []}
                  versions={versions.query.data ?? []}
                  current={compareFrom}
                  exclude={gitRef}
                  withEmpty
                />
              </select>
              <button type="submit" className={ideButton}>
                <GitCompare aria-hidden="true" className="size-3.5" />
                <span className="sr-only sm:not-sr-only">Compare</span>
              </button>
            </form>
          )}
          {contentServed !== "missing" ? (
            <a href={rawFileUrl(projectId, file.path, gitRef)} download className={ideButton}>
              <Download aria-hidden="true" className="size-3.5" />
              <span className="sr-only sm:not-sr-only">Download</span>
            </a>
          ) : null}
        </div>
      </div>

      {compare ? (
        <DiffPanel
          projectId={projectId}
          request={compare}
          served={diffServed}
          onClose={onCloseCompare}
        />
      ) : contentServed === "missing" ? (
        <Centered>
          <div className="w-full max-w-xl rounded-lg bg-card text-card-foreground">
            <WaitingOnBackend
              operation={FILE_OPS.content}
              feature="Reading file contents"
              phase="P3"
            />
          </div>
        </Centered>
      ) : content.isPending ? (
        <div className="space-y-2 p-4">
          <Skeleton className="h-4 w-2/3 bg-ide-raised" />
          <Skeleton className="h-4 w-1/2 bg-ide-raised" />
          <Skeleton className="h-4 w-3/5 bg-ide-raised" />
        </div>
      ) : content.isError ? (
        <Centered>
          {content.error instanceof ApiProblem && content.error.status === 404 ? (
            <p className="text-sm text-ide-muted">
              {file.path} does not exist at {gitRef}.
            </p>
          ) : (
            <div className="w-full max-w-xl rounded-lg bg-card text-card-foreground">
              <ProblemAlert error={content.error} onRetry={() => void content.refetch()} />
            </div>
          )}
        </Centered>
      ) : content.data.content === null || content.data.truncated ? (
        <Centered>
          <p className="max-w-md text-center text-sm text-ide-muted">
            {content.data.content === null
              ? "This file cannot be shown as text."
              : "This file is larger than 2 MiB, so only a download is offered."}
          </p>
          <a
            href={rawFileUrl(projectId, file.path, gitRef)}
            download
            className="inline-flex items-center gap-2 rounded-md bg-accent px-3 py-1.5 text-sm text-accent-foreground hover:bg-accent/90"
          >
            <Download aria-hidden="true" className="size-4" /> Download {baseName(file.path)}
          </a>
        </Centered>
      ) : (
        showText(content.data.content)
      )}
    </div>
  );
}

function Centered({ children }: { children: ReactNode }) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6">{children}</div>
  );
}

function AgentNote({ mark }: { mark: AgentMark }) {
  const info = roleInfo(mark.role);
  return (
    <span className="flex min-w-0 items-center gap-1.5 text-ide-muted">
      <MarkDot mark={mark} />
      <span className="text-ide-foreground">{info.name}</span>
      <span>{markLabel(mark.kind).toLowerCase()}</span>
      {mark.summary && mark.kind !== "assigned" ? (
        <span className="hidden max-w-80 truncate font-mono lg:inline" title={mark.summary}>
          {mark.summary}
        </span>
      ) : null}
      {mark.ts ? <span className="hidden xl:inline">{formatRelative(mark.ts)}</span> : null}
    </span>
  );
}

function DiffPanel({
  projectId,
  request,
  served,
  onClose,
}: {
  projectId: string;
  request: DiffRequest;
  served: Served;
  onClose: () => void;
}) {
  const diff = useFileDiff(projectId, request, served);
  if (served === "missing") {
    return (
      <Centered>
        <div className="w-full max-w-xl rounded-lg bg-card text-card-foreground">
          <WaitingOnBackend operation={FILE_OPS.diff} feature="File diffs" phase="P4" />
        </div>
      </Centered>
    );
  }
  return (
    <div className="ide-scroll min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
      <div className="flex flex-wrap items-center gap-2 text-xs text-ide-muted">
        <span>
          Changes from <span className="font-mono text-ide-foreground">{request.from}</span> to{" "}
          <span className="font-mono text-ide-foreground">{request.to}</span>
        </span>
        {diff.data ? (
          <span className="tabular">
            {diff.data.stats.files_changed} files,{" "}
            <span className="text-[#6ee7a0]">+{diff.data.stats.insertions}</span>{" "}
            <span className="text-[#fca5a5]">−{diff.data.stats.deletions}</span>
            {diff.data.from.commit_sha
              ? ` (${shortId(diff.data.from.commit_sha)}…${shortId(diff.data.to.commit_sha)})`
              : ""}
          </span>
        ) : null}
        <button
          type="button"
          onClick={onClose}
          className="ml-auto rounded-md border border-ide-border px-2 py-1 hover:bg-ide-raised"
        >
          Back to code
        </button>
      </div>
      {diff.isPending ? (
        <Skeleton className="h-40 bg-ide-raised" />
      ) : diff.isError ? (
        <div className="rounded-lg bg-card text-card-foreground">
          <ProblemAlert error={diff.error} onRetry={() => void diff.refetch()} />
        </div>
      ) : diff.data.files.length === 0 ? (
        <p className="py-8 text-center text-sm text-ide-muted">
          No differences between these refs.
        </p>
      ) : (
        <>
          {diff.data.files.map((file) => (
            <DiffFileView key={file.path} file={file} />
          ))}
          {diff.data.truncated ? (
            <p className="text-xs text-ide-muted">
              The diff was truncated. Open a single file to see all of its changes.
            </p>
          ) : null}
        </>
      )}
    </div>
  );
}

function SearchPanel({
  projectId,
  gitRef,
  served,
  onOpen,
}: {
  projectId: string;
  gitRef: string;
  served: Served;
  onOpen: (path: string, line: number | null) => void;
}) {
  const [draft, setDraft] = useState("");
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<SearchMode>("text");
  const results = useFileSearch(projectId, gitRef, query, mode, served);

  if (served === "missing") {
    return (
      <div className="p-3">
        <div className="rounded-lg bg-card p-3 text-card-foreground">
          <WaitingOnBackend compact operation={FILE_OPS.search} feature="Code search" phase="P4" />
        </div>
      </div>
    );
  }
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <form
        role="search"
        className="space-y-2 border-b border-ide-border p-3"
        onSubmit={(event) => {
          event.preventDefault();
          setQuery(draft.trim());
        }}
      >
        <label className="sr-only" htmlFor="file-search">
          Search files
        </label>
        <input
          id="file-search"
          value={draft}
          onChange={(e) => {
            setDraft(e.target.value);
          }}
          placeholder={mode === "text" ? "Search code" : "Search file names"}
          className={ideSelect}
        />
        <div
          className="flex items-center gap-3 text-xs text-ide-muted"
          role="radiogroup"
          aria-label="Search mode"
        >
          {(["text", "path"] as const).map((m) => (
            <label key={m} className="flex items-center gap-1.5">
              <input
                type="radio"
                name="search-mode"
                checked={mode === m}
                onChange={() => {
                  setMode(m);
                }}
              />
              {m === "text" ? "Contents" : "File names"}
            </label>
          ))}
          <button
            type="submit"
            className="ml-auto rounded-md border border-ide-border px-2 py-1 text-ide-foreground hover:bg-ide-raised"
          >
            Search
          </button>
        </div>
      </form>
      <div className="ide-scroll min-h-0 flex-1 overflow-y-auto">
        {query.length < 2 ? (
          <p className="p-3 text-xs text-ide-muted">
            Type at least two characters, then press Enter.
          </p>
        ) : results.isPending ? (
          <p className="p-3 text-xs text-ide-muted">Searching…</p>
        ) : results.isError ? (
          <div className="m-3 rounded-lg bg-card text-card-foreground">
            <ProblemAlert error={results.error} onRetry={() => void results.refetch()} />
          </div>
        ) : results.data.items.length === 0 ? (
          <p className="p-3 text-xs text-ide-muted">No matches for “{query}”.</p>
        ) : (
          <ul aria-label="Search results" className="py-1 text-[13px]">
            {results.data.items.map((hit, i) => (
              <li key={`${hit.path}:${String(hit.line ?? 0)}:${String(i)}`}>
                <button
                  type="button"
                  className="block w-full px-3 py-1.5 text-left hover:bg-ide-raised focus-visible:bg-ide-raised"
                  onClick={() => {
                    onOpen(hit.path, hit.line ?? null);
                  }}
                >
                  <span className="block truncate">
                    {hit.path}
                    {hit.line ? <span className="text-ide-muted">:{hit.line}</span> : null}
                  </span>
                  {hit.preview ? (
                    <span className="block truncate font-mono text-xs text-ide-muted">
                      {hit.preview}
                    </span>
                  ) : null}
                </button>
              </li>
            ))}
            {results.data.truncated ? (
              <li className="px-3 py-2 text-xs text-ide-muted">
                More matches exist; refine the search.
              </li>
            ) : null}
          </ul>
        )}
      </div>
    </div>
  );
}

const STATUS_LETTER: Record<string, { letter: string; className: string }> = {
  added: { letter: "A", className: "text-[#6ee7a0]" },
  modified: { letter: "M", className: "text-[#fcd34d]" },
  deleted: { letter: "D", className: "text-[#fca5a5]" },
  renamed: { letter: "R", className: "text-[#7fb0ff]" },
};

function ChangesPanel({
  projectId,
  gitRef,
  served,
  diffServed,
  onOpen,
}: {
  projectId: string;
  gitRef: string;
  served: Served;
  diffServed: Served;
  onOpen: (path: string | null, base: string) => void;
}) {
  const status = useFileStatus(projectId, gitRef, served);
  if (served === "missing") {
    return (
      <div className="p-3">
        <div className="rounded-lg bg-card p-3 text-card-foreground">
          <WaitingOnBackend
            compact
            operation={FILE_OPS.status}
            feature="Changed-file indicators"
            phase="P4"
          />
        </div>
      </div>
    );
  }
  if (status.isPending) return <p className="p-3 text-xs text-ide-muted">Loading changes…</p>;
  if (status.isError) {
    return (
      <div className="m-3 rounded-lg bg-card text-card-foreground">
        <ProblemAlert error={status.error} onRetry={() => void status.refetch()} />
      </div>
    );
  }
  // Without an earlier checkpoint the API compares with nothing: every file is an addition.
  const base = status.data.base_ref ?? EMPTY_REF;
  return (
    <div className="ide-scroll min-h-0 flex-1 overflow-y-auto">
      <div className="flex items-center gap-2 px-3 py-2 text-xs text-ide-muted">
        {status.data.base_ref ? (
          <span>
            {status.data.items.length} changed since <span className="font-mono">{base}</span>
          </span>
        ) : (
          <span>
            {status.data.items.length} {status.data.items.length === 1 ? "file" : "files"}; no
            earlier checkpoint to compare with
          </span>
        )}
        {status.data.items.length > 0 && diffServed !== "missing" ? (
          <button
            type="button"
            className="ml-auto rounded-md border border-ide-border px-2 py-0.5 text-ide-foreground hover:bg-ide-raised"
            onClick={() => {
              onOpen(null, base);
            }}
          >
            View all
          </button>
        ) : null}
      </div>
      {status.data.items.length === 0 ? (
        <p className="px-3 text-xs text-ide-muted">No changes at this ref.</p>
      ) : (
        <ul className="pb-2 text-[13px]">
          {status.data.items.map((item) => {
            const letter = STATUS_LETTER[item.status] ?? {
              letter: "•",
              className: "text-ide-muted",
            };
            return (
              <li key={item.path}>
                <button
                  type="button"
                  disabled={diffServed === "missing"}
                  title={
                    diffServed === "missing" ? "Diffs arrive in P4" : `Show changes in ${item.path}`
                  }
                  className="flex w-full items-center gap-2 px-3 py-1 text-left hover:bg-ide-raised disabled:cursor-default disabled:hover:bg-transparent"
                  onClick={() => {
                    onOpen(item.path, base);
                  }}
                >
                  <span
                    className={cn("w-3 font-mono text-xs", letter.className)}
                    title={item.status}
                  >
                    {letter.letter}
                    <span className="sr-only"> {item.status}</span>
                  </span>
                  <span className="min-w-0 flex-1 truncate">{item.path}</span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

/** Recent file activity from agent events (`agent.tool_call`, `task.committed`), newest first. */
function AgentActivity({
  marks,
  onOpen,
}: {
  marks: {
    key: string;
    path: string;
    role: string | null;
    kind: string;
    summary: string;
    ts: string;
  }[];
  onOpen: ((path: string) => void) | null;
}) {
  return (
    <section aria-label="Agent file activity" className="py-2">
      <h2 className="px-3 pb-1 text-xs font-medium text-ide-muted">Agent file activity</h2>
      {marks.length === 0 ? (
        <p className="px-3 pb-1 text-xs text-ide-muted">
          When an agent edits or commits a file, it shows up here live.
        </p>
      ) : (
        <ul className="text-xs">
          {marks.slice(0, 8).map((touch) => {
            const info = touch.role ? roleInfo(touch.role) : null;
            const body = (
              <>
                <span
                  aria-hidden="true"
                  className="mt-1 size-2 shrink-0 rounded-full"
                  style={{ backgroundColor: info?.accent ?? "#64748b" }}
                />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-ide-foreground">{touch.path}</span>
                  <span className="block truncate text-ide-muted">
                    {info ? `${info.name}, ` : ""}
                    {touch.kind === "commit" ? "committed" : "edited"} {formatRelative(touch.ts)}
                  </span>
                </span>
              </>
            );
            return (
              <li key={touch.key}>
                {onOpen ? (
                  <button
                    type="button"
                    className="flex w-full items-start gap-2 px-3 py-1 text-left hover:bg-ide-raised"
                    onClick={() => {
                      onOpen(touch.path);
                    }}
                  >
                    {body}
                  </button>
                ) : (
                  <div className="flex items-start gap-2 px-3 py-1">{body}</div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

export function FilesLink({ projectId, path }: { projectId: string; path: string }) {
  return (
    <Link
      to={`${projectUrl(projectId, "files")}?open=${encodeURIComponent(path)}`}
      className="font-mono text-accent hover:underline"
    >
      {path}
    </Link>
  );
}
