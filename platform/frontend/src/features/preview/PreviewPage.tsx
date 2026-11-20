import { useQueryClient } from "@tanstack/react-query";
import {
  ExternalLink,
  Hammer,
  Loader2,
  Maximize2,
  MessageSquareText,
  Minimize2,
  Monitor,
  Play,
  RefreshCw,
  RotateCcw,
  Smartphone,
  Square,
  Tablet,
  TriangleAlert,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router";

import type { PreviewSession, PreviewState } from "@/api/contract";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { useExecution } from "@/features/execution/store";
import { ChangeChat } from "@/features/preview/ChangeChat";
import { DemoSignIn } from "@/features/preview/DemoSignIn";
import {
  DEVICES,
  isRunning,
  previewHost,
  previewStatusTone,
} from "@/features/preview/preview-status";
import {
  canEditProject,
  previewKeys,
  useIssuePreviewUrl,
  usePreviewState,
  useRestartPreview,
  useStartPreview,
  useStopPreview,
} from "@/features/preview/queries";
import type { Device } from "@/features/preview/types";
import { useProject } from "@/features/projects/queries";
import { cn } from "@/lib/utils";

interface LiveSession extends PreviewSession {
  lastError: string | null;
}

/** `/projects/:projectId/preview`: the generated application, running in its preview sandbox. */
export function PreviewPage() {
  const { projectId = "" } = useParams();
  return <PreviewView key={projectId} projectId={projectId} />;
}

function PreviewView({ projectId }: { projectId: string }) {
  const client = useQueryClient();
  const project = useProject(projectId);
  const { available, query } = usePreviewState(projectId);
  const live = useExecution((s) => s.previews);

  // preview.status_changed / runtime_error arrived → re-read the authoritative session list.
  const firstLive = useRef(true);
  useEffect(() => {
    if (firstLive.current) {
      firstLive.current = false;
      return;
    }
    void client.invalidateQueries({ queryKey: previewKeys.state(projectId) });
  }, [client, projectId, live]);

  if (available === "missing") {
    return (
      <div className="p-6">
        <WaitingOnBackend
          operation="GET /api/v1/projects/{project_id}/preview"
          feature="Live application preview"
          phase="P4"
        />
      </div>
    );
  }
  if (query.isPending) {
    return (
      <div className="space-y-3 p-6">
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-96 w-full" />
      </div>
    );
  }
  if (query.isError) {
    return (
      <div className="p-6">
        <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
      </div>
    );
  }

  const sessions: LiveSession[] = query.data.sessions.map((s) => {
    const event = live[s.id];
    return { ...s, status: event?.status ?? s.status, lastError: event?.lastError ?? null };
  });
  return (
    <PreviewWorkspace
      projectId={projectId}
      sandbox={query.data.sandbox}
      sessions={sessions}
      canEdit={canEditProject(project.data?.my_role)}
    />
  );
}

/** Prefer the running frontend, then any running service, then the first one. */
function defaultSession(sessions: LiveSession[]): LiveSession | null {
  return (
    sessions.find((s) => s.service_name === "frontend" && isRunning(s.status)) ??
    sessions.find((s) => isRunning(s.status)) ??
    sessions[0] ??
    null
  );
}

interface WorkspaceProps {
  projectId: string;
  sandbox: PreviewState["sandbox"];
  sessions: LiveSession[];
  canEdit: boolean;
}

function PreviewWorkspace({ projectId, sandbox, sessions, canEdit }: WorkspaceProps) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [device, setDevice] = useState<Device>("desktop");
  const [frame, setFrame] = useState<{ sessionId: string; url: string } | null>(null);
  const [failedFor, setFailedFor] = useState<string | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  // The change chat sits beside the application; on a phone it takes the screen while open.
  const [chatOpen, setChatOpen] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const stage = useRef<HTMLDivElement>(null);

  const start = useStartPreview(projectId);
  const stop = useStopPreview(projectId);
  const restart = useRestartPreview(projectId);
  const issue = useIssuePreviewUrl(projectId);
  const { mutate: issueUrl, mutateAsync: issueUrlAsync, isPending: issuing } = issue.mutation;

  const selected = sessions.find((s) => s.id === selectedId) ?? defaultSession(sessions);
  const running = selected !== null && isRunning(selected.status);
  const activeFrame = running && frame?.sessionId === selected.id ? frame : null;

  // A running session without a frame gets one exchange URL (single-use, ≤ 15 min).
  const selectedKey = selected?.id ?? null;
  useEffect(() => {
    if (!selectedKey || !running || issuing || issue.available === "missing") return;
    if (frame?.sessionId === selectedKey || failedFor === selectedKey) return;
    issueUrl(selectedKey, {
      onSuccess: (result) => {
        setFrame({ sessionId: selectedKey, url: result.url });
      },
      onError: (error) => {
        setFailedFor(selectedKey);
        toast.error("Could not open the preview", error);
      },
    });
  }, [selectedKey, running, issuing, issue.available, frame, failedFor, issueUrl]);

  useEffect(() => {
    const onChange = () => {
      setFullscreen(document.fullscreenElement === stage.current && stage.current !== null);
    };
    document.addEventListener("fullscreenchange", onChange);
    return () => {
      document.removeEventListener("fullscreenchange", onChange);
    };
  }, []);

  const refresh = () => {
    if (!selected) return;
    setFailedFor(null);
    issueUrl(selected.id, {
      onSuccess: (result) => {
        setFrame({ sessionId: selected.id, url: result.url });
      },
      onError: (error) => {
        toast.error("Could not reload the preview", error);
      },
    });
  };

  const openInNewTab = async () => {
    if (!selected) return;
    try {
      // The frame's URL was already exchanged; a new tab needs its own single-use URL.
      const result = await issueUrlAsync(selected.id);
      window.open(result.url, "_blank", "noopener,noreferrer");
      toast.info("Preview opened in a new tab", "If nothing opened, allow pop-ups for this site.");
    } catch (error) {
      toast.error("Could not open the preview in a new tab", error);
    }
  };

  const toggleFullscreen = () => {
    if (document.fullscreenElement) {
      void document.exitFullscreen();
    } else {
      void stage.current?.requestFullscreen().catch((error: unknown) => {
        toast.error("Fullscreen is not available", error);
      });
    }
  };

  const editReason = canEdit
    ? null
    : "Only project editors and maintainers can control the preview";
  const deviceInfo = DEVICES.find((d) => d.id === device) ?? {
    id: "desktop",
    label: "Desktop",
    width: null,
    height: null,
  };
  const tone = selected
    ? previewStatusTone(selected.status)
    : sandbox
      ? previewStatusTone(sandbox.status)
      : null;

  const run = useExecution((s) => s.run);
  const building = run !== null && BUILDING.has(run.status);
  const startPreview = (ref: "head" | "run" = "head") => {
    setFrame(null);
    setFailedFor(null);
    start.mutation.mutate(ref, {
      onSuccess: () => {
        toast.ok(
          "Preview starting",
          ref === "run"
            ? "It runs what the build has finished so far; a panel in the app lists what is still being developed."
            : "Services come up in the preview sandbox; this view updates by itself.",
        );
      },
      onError: (error) => {
        toast.error("Could not start the preview", error);
      },
    });
  };

  // A finished change is in the latest checkpoint: the preview restarts on it.
  const showNewVersion = () => {
    setRefreshing(true);
    const begin = () => {
      setRefreshing(false);
      startPreview("head");
    };
    if (sessions.length > 0 && stop.available !== "missing") {
      stop.mutation.mutate(undefined, {
        onSuccess: begin,
        onError: (error) => {
          setRefreshing(false);
          toast.error("Could not restart the preview", error);
        },
      });
    } else {
      begin();
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border bg-card px-3 py-2 md:px-4">
        {sessions.length > 1 ? (
          <div
            role="radiogroup"
            aria-label="Service"
            className="flex rounded-md border border-border"
          >
            {sessions.map((s) => (
              <button
                key={s.id}
                type="button"
                role="radio"
                aria-checked={selected?.id === s.id}
                onClick={() => {
                  setSelectedId(s.id);
                }}
                className={cn(
                  "flex items-center gap-1.5 rounded-md px-2.5 py-1 text-sm capitalize",
                  selected?.id === s.id
                    ? "bg-muted font-medium"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    "size-2 rounded-full",
                    isRunning(s.status)
                      ? "bg-success-fill"
                      : previewStatusTone(s.status).tone === "fail"
                        ? "bg-danger-fill"
                        : "bg-muted-foreground/50",
                  )}
                />
                {s.service_name}
              </button>
            ))}
          </div>
        ) : selected ? (
          <span className="text-sm font-medium capitalize">{selected.service_name}</span>
        ) : null}
        {tone ? <StatusBadge tone={tone.tone} label={tone.label} /> : null}
        {activeFrame ? (
          <span
            className="min-w-0 truncate font-mono text-xs text-muted-foreground"
            title="Preview URL"
          >
            {previewHost(activeFrame.url)}
          </span>
        ) : null}

        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <div
            role="radiogroup"
            aria-label="Device"
            className="flex rounded-md border border-border"
          >
            {DEVICES.map((d) => {
              const Icon = d.id === "desktop" ? Monitor : d.id === "tablet" ? Tablet : Smartphone;
              return (
                <button
                  key={d.id}
                  type="button"
                  role="radio"
                  aria-checked={device === d.id}
                  aria-label={d.label}
                  title={d.width ? `${d.label} (${String(d.width)} px)` : d.label}
                  onClick={() => {
                    setDevice(d.id);
                  }}
                  className={cn(
                    "rounded-md p-1.5 text-muted-foreground hover:text-foreground max-sm:p-2.5 pointer-coarse:p-2.5",
                    device === d.id && "bg-muted text-foreground",
                  )}
                >
                  <Icon aria-hidden="true" className="size-4" />
                </button>
              );
            })}
          </div>
          <Button
            size="sm"
            variant="ghost"
            disabled={!running || issuing || issue.available === "missing"}
            onClick={refresh}
            title="Reload with a fresh preview link"
          >
            {issuing ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <RefreshCw aria-hidden="true" className="size-4" />
            )}
            <span className="hidden lg:inline">Refresh</span>
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={!running || issuing || issue.available === "missing"}
            onClick={() => void openInNewTab()}
            title="Open in a new tab"
          >
            <ExternalLink aria-hidden="true" className="size-4" />
            <span className="hidden lg:inline">Open in new tab</span>
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={!activeFrame}
            onClick={toggleFullscreen}
            title="Fullscreen"
          >
            <Maximize2 aria-hidden="true" className="size-4" />
            <span className="hidden lg:inline">Fullscreen</span>
          </Button>
          {selected && running ? (
            <Button
              size="sm"
              variant="outline"
              disabled={
                editReason !== null || restart.available === "missing" || restart.mutation.isPending
              }
              title={editReason ?? `Restart ${selected.service_name}`}
              onClick={() => {
                restart.mutation.mutate(selected.service_name, {
                  onSuccess: () => {
                    setFrame(null);
                    toast.ok(`Restarting ${selected.service_name}`);
                  },
                  onError: (error) => {
                    toast.error("Could not restart the service", error);
                  },
                });
              }}
            >
              <RotateCcw aria-hidden="true" className="size-4" />
              <span className="hidden lg:inline">Restart</span>
            </Button>
          ) : null}
          <DemoSignIn sessions={sessions} />
          <Button
            size="sm"
            variant="outline"
            className={cn(chatOpen && "bg-muted")}
            aria-pressed={chatOpen}
            onClick={() => {
              setChatOpen((open) => !open);
            }}
            title="Describe a change; it is planned, approved and built"
          >
            <MessageSquareText aria-hidden="true" className="size-4" />
            <span className="hidden sm:inline">Ask for changes</span>
          </Button>
          {sessions.length > 0 ? (
            <Button
              size="sm"
              variant="outline"
              className="text-destructive hover:bg-destructive/10"
              disabled={
                editReason !== null || stop.available === "missing" || stop.mutation.isPending
              }
              title={editReason ?? "Stop all preview services"}
              onClick={() => {
                stop.mutation.mutate(undefined, {
                  onSuccess: () => {
                    setFrame(null);
                    toast.ok("Preview stopping");
                  },
                  onError: (error) => {
                    toast.error("Could not stop the preview", error);
                  },
                });
              }}
            >
              <Square aria-hidden="true" className="size-3.5 fill-current" />
              <span className="hidden lg:inline">Stop</span>
            </Button>
          ) : null}
        </div>
      </div>

      {selected?.lastError ? (
        <div
          role="alert"
          className="flex shrink-0 items-start gap-2 border-b border-destructive/30 bg-destructive/5 px-4 py-2 text-sm"
        >
          <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-destructive" />
          <p className="min-w-0 break-words">
            <span className="font-medium text-destructive">
              Runtime error in {selected.service_name}:{" "}
            </span>
            <span className="font-mono text-xs">{selected.lastError}</span>
          </p>
        </div>
      ) : null}

      <div className="flex min-h-0 flex-1">
        <div
          ref={stage}
          className={cn(
            "flex min-h-0 flex-1 justify-center overflow-auto bg-muted/60",
            device !== "desktop" && "p-4",
            fullscreen && "bg-background",
            chatOpen && "hidden lg:flex",
          )}
        >
          {activeFrame ? (
            <div
              className={cn(
                "relative flex h-full flex-col overflow-hidden bg-white",
                device === "desktop" ? "w-full" : "rounded-xl border border-border shadow-lg",
              )}
              style={
                deviceInfo.width
                  ? {
                      width: deviceInfo.width,
                      maxWidth: "100%",
                      maxHeight: deviceInfo.height ?? undefined,
                    }
                  : undefined
              }
            >
              {fullscreen ? (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={toggleFullscreen}
                  className="absolute top-2 right-2 z-10 bg-card"
                >
                  <Minimize2 aria-hidden="true" className="size-4" /> Exit fullscreen
                </Button>
              ) : null}
              {/*
              The preview runs on its own origin (preview-gateway, ADR-006), never on the app origin,
              so allow-same-origin only lets the app use its own cookies and storage; it cannot reach
              this page. allow-popups lets generated apps open links.
            */}
              <iframe
                key={activeFrame.url}
                src={activeFrame.url}
                title={`Preview of ${selected?.service_name ?? "the application"}`}
                sandbox="allow-scripts allow-forms allow-same-origin allow-popups"
                referrerPolicy="no-referrer"
                className="h-full w-full flex-1 border-0"
              />
            </div>
          ) : (
            <NotRunning
              sandbox={sandbox}
              sessions={sessions}
              issuing={issuing && running}
              failed={failedFor !== null && failedFor === selected?.id}
              onRetry={refresh}
              urlMissing={issue.available === "missing"}
              startMissing={start.available === "missing"}
              starting={start.mutation.isPending}
              editReason={editReason}
              onStart={() => {
                startPreview("head");
              }}
              building={building}
              onStartBuild={() => {
                startPreview("run");
              }}
            />
          )}
        </div>
        {chatOpen ? (
          <aside
            aria-label="Change chat"
            className="flex min-h-0 w-full flex-col border-l border-border lg:w-[380px] lg:shrink-0"
          >
            <ChangeChat
              projectId={projectId}
              canEdit={canEdit}
              showingNewVersion={refreshing || start.mutation.isPending}
              onShowNewVersion={showNewVersion}
              onClose={() => {
                setChatOpen(false);
              }}
            />
          </aside>
        ) : null}
      </div>
    </div>
  );
}

interface NotRunningProps {
  sandbox: WorkspaceProps["sandbox"];
  sessions: LiveSession[];
  issuing: boolean;
  failed: boolean;
  onRetry: () => void;
  urlMissing: boolean;
  startMissing: boolean;
  starting: boolean;
  editReason: string | null;
  onStart: () => void;
  /** A build is running: offer a preview of what it has merged so far. */
  building: boolean;
  onStartBuild: () => void;
}

const BUILDING = new Set(["queued", "running", "paused", "waiting_approval", "budget_exhausted"]);

function NotRunning({
  sandbox,
  sessions,
  issuing,
  failed,
  onRetry,
  urlMissing,
  startMissing,
  starting,
  editReason,
  onStart,
  building,
  onStartBuild,
}: NotRunningProps) {
  const anyRunning = sessions.some((s) => isRunning(s.status));
  const busy =
    sessions.some((s) => previewStatusTone(s.status).tone === "busy") ||
    (sandbox !== null && previewStatusTone(sandbox.status).tone === "busy");
  let title: string;
  if (issuing) title = "Opening the preview…";
  else if (anyRunning && urlMissing) title = "The preview is running";
  else if (anyRunning && failed) title = "The preview link could not be issued";
  else if (busy) title = "The preview is starting";
  else if (sessions.length === 0) title = "The preview is not running";
  else title = "No preview service is running";

  return (
    <div className="m-auto w-full max-w-lg p-4">
      <section
        aria-label="Preview status"
        className="space-y-4 rounded-lg border border-border bg-card p-6"
      >
        <div className="flex items-center gap-2">
          {issuing || busy ? (
            <Loader2 aria-hidden="true" className="size-5 animate-spin text-accent" />
          ) : null}
          <h1 className="text-lg font-semibold">{title}</h1>
        </div>
        {sandbox ? (
          <p className="flex flex-wrap items-center gap-2 text-sm">
            <span className="text-muted-foreground">Preview sandbox</span>
            <StatusBadge {...previewStatusTone(sandbox.status)} />
            {sandbox.image ? (
              <code className="font-mono text-xs text-muted-foreground">{sandbox.image}</code>
            ) : null}
          </p>
        ) : (
          <p className="text-sm text-muted-foreground">
            No preview sandbox exists for this project. Starting the preview runs the generated
            application from the project&apos;s current code in an isolated sandbox.
          </p>
        )}
        {sessions.length > 0 ? (
          <ul className="divide-y divide-border rounded-md border border-border text-sm">
            {sessions.map((s) => (
              <li key={s.id} className="flex items-center justify-between gap-3 px-3 py-2">
                <span className="capitalize">{s.service_name}</span>
                <span className="flex items-center gap-2">
                  <span className="font-mono text-xs text-muted-foreground">
                    :{s.container_port}
                  </span>
                  <StatusBadge {...previewStatusTone(s.status)} />
                </span>
              </li>
            ))}
          </ul>
        ) : null}
        {anyRunning && urlMissing ? (
          <WaitingOnBackend
            compact
            operation="POST /api/v1/projects/{project_id}/preview/{preview_id}/url"
            feature="Viewing the preview"
            phase="P4"
          />
        ) : anyRunning && failed ? (
          <Button size="sm" variant="outline" onClick={onRetry}>
            <RefreshCw aria-hidden="true" className="size-4" /> Try again
          </Button>
        ) : !anyRunning && !busy ? (
          startMissing ? (
            <WaitingOnBackend
              compact
              operation="POST /api/v1/projects/{project_id}/preview/start"
              feature="Starting the preview"
              phase="P4"
            />
          ) : (
            <div className="space-y-1.5">
              <Button
                size="sm"
                disabled={starting || editReason !== null}
                onClick={onStart}
                className="bg-accent text-accent-foreground hover:bg-accent/90"
              >
                {starting ? (
                  <Loader2 aria-hidden="true" className="size-4 animate-spin" />
                ) : (
                  <Play aria-hidden="true" className="size-4" />
                )}
                Start preview
              </Button>
              {building ? (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={starting || editReason !== null}
                  onClick={onStartBuild}
                >
                  <Hammer aria-hidden="true" className="size-4" /> Preview the build so far
                </Button>
              ) : null}
              {editReason ? <p className="text-xs text-muted-foreground">{editReason}</p> : null}
            </div>
          )
        ) : null}
      </section>
    </div>
  );
}
