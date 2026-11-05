/** Preview resources not covered by `contract.ts` (13 §2.18, §4.1). */

/** `POST /preview/{preview_id}/url`: a single-use exchange URL on the preview origin (09 SC-35). */
export interface PreviewUrl {
  url: string;
  expires_in: number;
}

/** `POST /sandboxes/{sandbox_id}/terminal/ticket`: one-time WebSocket ticket. */
export interface TerminalTicket {
  ticket: string;
  expires_in: number;
}

export type Device = "desktop" | "tablet" | "mobile";
