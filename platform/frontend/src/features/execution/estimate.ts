import type { RunEstimate, RunForecast } from "@/api/contract";

export type { RunEstimate, RunForecast };

/** "$7.10" from the API's decimal string. */
export function formatUsd(value: string): string {
  const amount = Number(value);
  return Number.isFinite(amount) ? `$${amount.toFixed(2)}` : `$${value}`;
}

/** "$5.20–$9.80" with the typical figure, and where the figures come from. */
export function estimateText(estimate: RunEstimate): { range: string; detail: string } {
  const range = `${formatUsd(estimate.p25_usd)}–${formatUsd(estimate.p75_usd)}`;
  const typical = `typically ${formatUsd(estimate.p50_usd)}`;
  const source =
    estimate.basis === "history"
      ? `from what ${String(estimate.samples)} finished tasks cost`
      : "from default figures: too few finished tasks to learn from yet";
  return { range, detail: `${typical}, ${source}` };
}

/** "heading for $6.90–$8.40" for an active run, with how many tasks are left. */
export function forecastText(forecast: RunForecast): { range: string; detail: string } {
  const range =
    forecast.p25_usd === forecast.p75_usd
      ? formatUsd(forecast.p50_usd)
      : `${formatUsd(forecast.p25_usd)}–${formatUsd(forecast.p75_usd)}`;
  const left =
    forecast.remaining_tasks === 1 ? "1 task" : `${String(forecast.remaining_tasks)} tasks`;
  const source =
    forecast.basis === "plan"
      ? "at the plan's expected cost per task"
      : "at this run's average so far";
  return { range, detail: `${left} left, ${source}` };
}

/** Is `value` an estimate the API served (older runs have none)? */
export function isEstimate(value: unknown): value is RunEstimate {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.p25_usd === "string" &&
    typeof v.p50_usd === "string" &&
    typeof v.p75_usd === "string" &&
    typeof v.basis === "string"
  );
}
