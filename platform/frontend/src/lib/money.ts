/**
 * The API sends money as decimal strings with six places ("4.000000"). These helpers format
 * them for people without converting to floating point, so no rounding sneaks in.
 */

/** "4.000000" → "$4.00", "0.125000" → "$0.125", "0.000800" → "$0.0008"; null → "–". */
export function formatUsd(value: string | null | undefined): string {
  if (value === null || value === undefined) return "–";
  const negative = value.startsWith("-");
  const [whole = "0", fraction = ""] = (negative ? value.slice(1) : value).split(".");
  const trimmed = fraction.replace(/0+$/, "");
  return `${negative ? "-" : ""}$${whole}.${trimmed.padEnd(2, "0")}`;
}

/** Share of a limit used, 0–100 (for progress bars); null without a limit. */
export function percentOf(spent: string, limit: string | null): number | null {
  if (limit === null) return null;
  const total = Number(limit);
  if (total <= 0) return 100;
  return Math.min(100, Math.round((Number(spent) / total) * 100));
}
