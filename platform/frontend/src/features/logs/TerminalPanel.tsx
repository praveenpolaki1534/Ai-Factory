import { Loader2, ShieldAlert, SquareTerminal } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { ApiProblem } from "@/api/http";
import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { Skeleton } from "@/components/status";
import { Button } from "@/components/ui/button";
import { useTerminalTicket } from "@/features/logs/queries";
import {
  type ClientFrame,
  closeMessage,
  inputFrames,
  parseServerFrame,
  PING_INTERVAL_MS,
  terminalUrl,
} from "@/features/logs/terminal-protocol";
import type { TerminalHandle } from "@/features/logs/terminal-runtime";
import { isRunning } from "@/features/preview/preview-status";
import { usePreviewState } from "@/features/preview/queries";
import type { TerminalTicket } from "@/features/preview/types";

interface Props {
  projectId: string;
  canEdit: boolean;
}

/**
 * Interactive shell inside the project's preview sandbox (13 §4). There is no host terminal: the
 * API only issues tickets for the preview sandbox, and the server enforces it again on connect.
 */
export function TerminalPanel({ projectId, canEdit }: Props) {
  const preview = usePreviewState(projectId);
  const ticket = useTerminalTicket(projectId);
  const [sessionKey, setSessionKey] = useState<number | null>(null);
  const [ended, setEnded] = useState<string | null>(null);
  const onEnd = useCallback((message: string) => {
    setSessionKey(null);
    setEnded(message);
  }, []);

  if (preview.available === "missing") {
    return (
      <Shell>
        <WaitingOnBackend
          operation="GET /api/v1/projects/{project_id}/preview"
          feature="The preview terminal"
          phase="P7"
          className="border-ide-border text-ide-foreground"
        />
      </Shell>
    );
  }
  if (ticket.available === "missing") {
    return (
      <Shell>
        <WaitingOnBackend
          operation="POST /api/v1/projects/{project_id}/sandboxes/{sandbox_id}/terminal/ticket"
          feature="The preview terminal"
          phase="P7"
          className="border-ide-border text-ide-foreground"
        />
      </Shell>
    );
  }
  if (preview.query.isPending) {
    return (
      <Shell>
        <Skeleton className="h-40 w-full bg-ide-raised" />
      </Shell>
    );
  }
  const sandbox = preview.query.data?.sandbox ?? null;
  // A sandbox being provisioned has no id yet: there is nothing to open a shell in.
  const sandboxId = sandbox?.id ?? null;
  if (!sandbox || sandboxId === null || !isRunning(sandbox.status)) {
    return (
      <Shell>
        <div className="mx-auto max-w-md space-y-3 py-10 text-center text-sm">
          <SquareTerminal aria-hidden="true" className="mx-auto size-6 text-ide-muted" />
          <p className="font-medium">The terminal opens inside the running preview</p>
          <p className="text-ide-muted">
            {sandbox
              ? `The preview sandbox is ${sandbox.status.replace(/_/g, " ")}. Start it from the preview to open a shell.`
              : "This project has no preview sandbox. Start the preview to open a shell next to the running application."}
          </p>
          <Link
            to={projectUrl(projectId, "preview")}
            className="inline-block text-ide-accent hover:underline"
          >
            Go to the preview
          </Link>
        </div>
      </Shell>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div
        role="note"
        className="flex shrink-0 items-center gap-2 border-b border-ide-border bg-ide-raised px-4 py-2 text-xs"
      >
        <ShieldAlert aria-hidden="true" className="size-4 shrink-0 text-warning-fill" />
        <span>
          Sessions are recorded. Commands and output are stored with the project&apos;s audit log.
          The shell runs in the preview sandbox without network access.
        </span>
      </div>
      {sessionKey !== null ? (
        <TerminalSession
          key={sessionKey}
          projectId={projectId}
          sandboxId={sandboxId}
          requestTicket={ticket.mutation.mutateAsync}
          onEnd={onEnd}
        />
      ) : (
        <Shell>
          <div className="space-y-3 py-6 text-sm">
            {ended ? <p role="status">{ended}</p> : null}
            <Button
              size="sm"
              disabled={!canEdit}
              title={
                canEdit
                  ? "Open a shell in the preview sandbox"
                  : "Only project editors and maintainers can open a terminal"
              }
              onClick={() => {
                setEnded(null);
                setSessionKey(Date.now());
              }}
              className="bg-accent text-accent-foreground hover:bg-accent/90"
            >
              <SquareTerminal aria-hidden="true" className="size-4" />
              {ended ? "Open a new session" : "Open terminal"}
            </Button>
            {canEdit ? null : (
              <p className="text-xs text-ide-muted">
                Only project editors and maintainers can open a terminal.
              </p>
            )}
          </div>
        </Shell>
      )}
    </div>
  );
}

function Shell({ children }: { children: ReactNode }) {
  return <div className="flex-1 overflow-auto px-4 py-4">{children}</div>;
}

function errorText(error: unknown): string {
  if (error instanceof ApiProblem)
    return error.problem?.detail ?? error.problem?.title ?? error.message;
  return error instanceof Error ? error.message : "The terminal could not be opened.";
}

interface SessionProps {
  projectId: string;
  sandboxId: string;
  requestTicket: (sandboxId: string) => Promise<TerminalTicket>;
  onEnd: (message: string) => void;
}

function TerminalSession({ projectId, sandboxId, requestTicket, onEnd }: SessionProps) {
  const host = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    // An object, so the async task sees the cleanup's write (and the type checker agrees).
    const life = { cancelled: false };
    let socket: WebSocket | null = null;
    let terminal: TerminalHandle | null = null;
    let ping: ReturnType<typeof setInterval> | null = null;
    let observer: ResizeObserver | null = null;
    let serverError: string | null = null;

    const send = (frame: ClientFrame) => {
      if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(frame));
    };
    const finish = (message: string) => {
      if (!life.cancelled) onEnd(message);
    };

    void (async () => {
      try {
        const [issued, runtime] = await Promise.all([
          requestTicket(sandboxId),
          import("@/features/logs/terminal-runtime"),
        ]);
        if (life.cancelled || !host.current) return;
        const term = runtime.createTerminal(host.current);
        terminal = term;
        const ws = new WebSocket(terminalUrl(projectId, sandboxId, issued.ticket));
        socket = ws;
        ws.onopen = () => {
          setOpen(true);
          send({ t: "resize", ...term.fit() });
          term.focus();
          ping = setInterval(() => {
            send({ t: "ping" });
          }, PING_INTERVAL_MS);
        };
        ws.onmessage = (event: MessageEvent) => {
          const frame = parseServerFrame(event.data);
          if (!frame) return;
          if (frame.t === "out") term.write(frame.d);
          else if (frame.t === "exit")
            term.write(`\r\n[shell exited with code ${String(frame.code)}]\r\n`);
          else if (frame.t === "err") serverError = frame.msg || frame.code.replace(/_/g, " ");
        };
        ws.onclose = (event: CloseEvent) => {
          finish(
            serverError && event.code !== 1000
              ? `${closeMessage(event.code)} ${serverError}`
              : closeMessage(event.code),
          );
        };
        term.onData((data) => {
          for (const frame of inputFrames(data)) send(frame);
        });
        if (typeof ResizeObserver !== "undefined") {
          observer = new ResizeObserver(() => {
            send({ t: "resize", ...term.fit() });
          });
          observer.observe(host.current);
        }
      } catch (error) {
        finish(errorText(error));
      }
    })();

    return () => {
      life.cancelled = true;
      if (ping) clearInterval(ping);
      observer?.disconnect();
      socket?.close(1000);
      terminal?.dispose();
    };
  }, [projectId, sandboxId, requestTicket, onEnd]);

  return (
    <div className="relative flex min-h-0 flex-1 flex-col">
      {open ? null : (
        <p role="status" className="flex items-center gap-2 px-4 py-2 text-sm text-ide-muted">
          <Loader2 aria-hidden="true" className="size-4 animate-spin" /> Connecting to the preview
          sandbox…
        </p>
      )}
      <div ref={host} aria-label="Preview sandbox terminal" className="min-h-0 flex-1 px-2 py-2" />
    </div>
  );
}
