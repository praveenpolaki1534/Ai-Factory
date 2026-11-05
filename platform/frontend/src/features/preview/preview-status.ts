import type { Tone } from "@/components/status";
import type { Device } from "@/features/preview/types";

/** Preview session / sandbox status (08 §D2, §C3) → badge. Unknown values are shown as sent. */
export function previewStatusTone(status: string): { tone: Tone; label: string } {
  switch (status) {
    case "provisioning":
      return { tone: "busy", label: "Provisioning" };
    case "starting":
      return { tone: "busy", label: "Starting" };
    case "running":
    case "ready":
      return { tone: "ok", label: "Running" };
    case "restarting":
      return { tone: "busy", label: "Restarting" };
    case "stopping":
      return { tone: "busy", label: "Stopping" };
    case "stopped":
      return { tone: "idle", label: "Stopped" };
    case "expired":
      return { tone: "idle", label: "Expired" };
    case "failed":
    case "error":
      return { tone: "fail", label: "Failed" };
    case "crashed":
      return { tone: "fail", label: "Crashed" };
    default:
      return { tone: "idle", label: status.replace(/_/g, " ") };
  }
}

const TRANSITIONAL: ReadonlySet<string> = new Set([
  "provisioning",
  "starting",
  "restarting",
  "stopping",
]);

export function isTransitional(status: string): boolean {
  return TRANSITIONAL.has(status);
}

export function isRunning(status: string): boolean {
  return status === "running" || status === "ready";
}

/** Client-side frame widths; the server never sees the device choice (13 §2.18). */
export const DEVICES: readonly {
  id: Device;
  label: string;
  width: number | null;
  height: number | null;
}[] = [
  { id: "desktop", label: "Desktop", width: null, height: null },
  { id: "tablet", label: "Tablet", width: 820, height: 1180 },
  { id: "mobile", label: "Mobile", width: 390, height: 844 },
];

/** Host of an issued URL, shown as "Preview URL" without the single-use token. */
export function previewHost(url: string): string {
  try {
    const parsed = new URL(url);
    return `${parsed.protocol}//${parsed.host}`;
  } catch {
    return "";
  }
}
