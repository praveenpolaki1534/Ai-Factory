/** Display formatting for counts, durations and times. Money lives in `money.ts`. */

/** 1840221 → "1.84M", 21877 → "21.9K", 512 → "512". */
export function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  const abs = Math.abs(value);
  if (abs >= 1e9) return `${(value / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(2)}M`;
  if (abs >= 1e4) return `${(value / 1e3).toFixed(1)}K`;
  return value.toLocaleString("en-US");
}

/** Float dollars (event sums) → "$0.41"; tiny amounts keep their significant digits. */
export function formatUsdNumber(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  if (value === 0) return "$0.00";
  if (Math.abs(value) < 0.01) return `$${value.toPrecision(2)}`;
  return `$${value.toFixed(2)}`;
}

/** Seconds → "45s", "12m 04s", "2h 15m". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0)
    return "–";
  const s = Math.floor(seconds);
  if (s < 60) return `${String(s)}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${String(m)}m ${String(s % 60).padStart(2, "0")}s`;
  const h = Math.floor(m / 60);
  return `${String(h)}h ${String(m % 60).padStart(2, "0")}m`;
}

export function secondsBetween(
  from: string | null | undefined,
  to: string | null | undefined,
): number | null {
  if (!from) return null;
  const start = Date.parse(from);
  const end = to ? Date.parse(to) : Date.now();
  if (Number.isNaN(start) || Number.isNaN(end)) return null;
  return Math.max(0, (end - start) / 1000);
}

const TIME = new Intl.DateTimeFormat(undefined, {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});
const DATE_TIME = new Intl.DateTimeFormat(undefined, {
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return "–";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "–" : TIME.format(date);
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "–";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "–" : DATE_TIME.format(date);
}

/**
 * "just now", "4 min ago", "3 h ago", else a date; a time ahead reads "in 4 min", "in 3 h" or its
 * date. Within 45 s either way is "just now", so a server clock a little ahead reads naturally.
 * (A time ahead read "just now" before, so an approval due in a week said "Expires just now".)
 */
export function formatRelative(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "–";
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "–";
  const diff = Math.round((now - t) / 1000);
  if (Math.abs(diff) < 45) return "just now";
  if (diff < 0) {
    const ahead = -diff;
    if (ahead < 3600) return `in ${String(Math.round(ahead / 60))} min`;
    if (ahead < 86_400) return `in ${String(Math.round(ahead / 3600))} h`;
    return formatDateTime(iso);
  }
  if (diff < 3600) return `${String(Math.round(diff / 60))} min ago`;
  if (diff < 86_400) return `${String(Math.round(diff / 3600))} h ago`;
  return formatDateTime(iso);
}

export function shortId(id: string | null | undefined): string {
  if (!id) return "–";
  return id.replace(/-/g, "").slice(-8);
}

export function percent(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  return `${(value * 100).toFixed(digits)}%`;
}
