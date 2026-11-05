/** WebSocket terminal protocol (13 §4): URL, frames and close codes. */

export function terminalUrl(
  projectId: string,
  sandboxId: string,
  ticket: string,
  location: Location = window.location,
): string {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const path = `/api/v1/projects/${encodeURIComponent(projectId)}/sandboxes/${encodeURIComponent(sandboxId)}/terminal`;
  return `${scheme}://${location.host}${path}?ticket=${encodeURIComponent(ticket)}`;
}

export type ClientFrame =
  { t: "in"; d: string } | { t: "resize"; cols: number; rows: number } | { t: "ping" };

export type ServerFrame =
  | { t: "out"; d: string }
  | { t: "exit"; code: number }
  | { t: "err"; code: string; msg: string }
  | { t: "pong" };

export function parseServerFrame(data: unknown): ServerFrame | null {
  if (typeof data !== "string") return null;
  try {
    const frame = JSON.parse(data) as Record<string, unknown>;
    switch (frame.t) {
      case "out":
        return typeof frame.d === "string" ? { t: "out", d: frame.d } : null;
      case "exit":
        return { t: "exit", code: typeof frame.code === "number" ? frame.code : 0 };
      case "err":
        return {
          t: "err",
          code: typeof frame.code === "string" ? frame.code : "error",
          msg: typeof frame.msg === "string" ? frame.msg : "",
        };
      case "pong":
        return { t: "pong" };
      default:
        return null;
    }
  } catch {
    return null;
  }
}

/** Input ≤ 4 KiB per frame (13 §4.3): split larger pastes. */
export const MAX_INPUT_BYTES = 4096;

export function inputFrames(data: string): ClientFrame[] {
  const frames: ClientFrame[] = [];
  const encoder = new TextEncoder();
  let chunk = "";
  let size = 0;
  for (const char of data) {
    const bytes = encoder.encode(char).length;
    if (size + bytes > MAX_INPUT_BYTES) {
      frames.push({ t: "in", d: chunk });
      chunk = "";
      size = 0;
    }
    chunk += char;
    size += bytes;
  }
  if (chunk) frames.push({ t: "in", d: chunk });
  return frames;
}

export const PING_INTERVAL_MS = 20_000;

/** Close codes (13 §4.2) in plain language. */
export function closeMessage(code: number): string {
  switch (code) {
    case 1000:
      return "The terminal session ended.";
    case 1006:
      return "The connection to the terminal was lost.";
    case 4401:
      return "The terminal ticket expired or is not valid. Open the terminal again.";
    case 4403:
      return "You do not have access to this terminal.";
    case 4408:
      return "The session closed after 15 minutes without input.";
    case 4409:
      return "The sandbox is busy with a running task. Try again when it finishes.";
    case 4413:
      return "Input was sent faster than the terminal accepts, so the session closed.";
    case 4429:
      return "Too many terminal sessions are open. Close another one first.";
    case 4500:
      return "The sandbox reported an error and closed the terminal.";
    default:
      return `The terminal closed (code ${String(code)}).`;
  }
}
