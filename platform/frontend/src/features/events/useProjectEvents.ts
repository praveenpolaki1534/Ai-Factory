/**
 * Live project events over SSE (ADR-011, 13 §2.19). The browser's EventSource reconnects by itself
 * and resends `Last-Event-ID`, so the server backfills anything missed while disconnected.
 * Events are named by type (`event: document.uploaded`), so each type needs its own listener.
 */
import { useEffect, useEffectEvent, useState } from "react";

export type StreamState = "connecting" | "open" | "reconnecting" | "closed";

export interface ProjectEvent {
  id: string;
  type: string;
  ts: string;
  data: Record<string, unknown>;
}

const MAX_EVENTS = 50;

function parseEvent(message: MessageEvent<string>): ProjectEvent | null {
  try {
    const envelope = JSON.parse(message.data) as Partial<ProjectEvent> & { type?: string };
    if (typeof envelope.type !== "string" || typeof envelope.ts !== "string") return null;
    return {
      id: message.lastEventId,
      type: envelope.type,
      ts: envelope.ts,
      data: envelope.data ?? {},
    };
  } catch {
    return null;
  }
}

export function useProjectEvents(
  projectId: string | undefined,
  types: readonly string[],
  onEvent?: (event: ProjectEvent) => void,
): { state: StreamState; events: ProjectEvent[] } {
  const [state, setState] = useState<StreamState>("connecting");
  const [events, setEvents] = useState<ProjectEvent[]>([]);
  const notify = useEffectEvent((event: ProjectEvent) => onEvent?.(event));
  const typeKey = types.join(",");

  // One stream per mounted view: callers key the view by project id, so state starts fresh.
  useEffect(() => {
    if (!projectId) return undefined;
    const source = new EventSource(`/api/v1/projects/${encodeURIComponent(projectId)}/events`, {
      withCredentials: true,
    });
    const receive = (message: MessageEvent<string>) => {
      const event = parseEvent(message);
      if (!event) return;
      setEvents((current) => [event, ...current].slice(0, MAX_EVENTS));
      notify(event);
    };
    const listeners = typeKey.split(",").filter(Boolean);
    for (const type of listeners) source.addEventListener(type, receive);
    source.addEventListener("reset", () => {
      // Access was revoked (or the stream was reset): stop; the page shows "offline".
      source.close();
      setState("closed");
    });
    source.onopen = () => {
      setState("open");
    };
    source.onerror = () => {
      setState(source.readyState === EventSource.CLOSED ? "closed" : "reconnecting");
    };
    return () => {
      for (const type of listeners) source.removeEventListener(type, receive);
      source.close();
    };
  }, [projectId, typeKey]);

  return { state, events };
}
