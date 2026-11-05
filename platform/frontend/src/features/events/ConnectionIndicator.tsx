import { StatusBadge, type Tone } from "@/components/status";
import type { StreamState } from "@/features/events/useProjectEvents";

const LABELS: Record<StreamState, { tone: Tone; label: string }> = {
  connecting: { tone: "busy", label: "Connecting" },
  open: { tone: "ok", label: "Live" },
  reconnecting: { tone: "warn", label: "Reconnecting" },
  closed: { tone: "fail", label: "Offline" },
};

/** Live-data connection state, always visible next to live views (02 §8 global rules). */
export function ConnectionIndicator({ state }: { state: StreamState }) {
  const { tone, label } = LABELS[state];
  return (
    <span aria-live="polite" title="Live updates connection">
      <StatusBadge tone={tone} label={label} />
    </span>
  );
}
