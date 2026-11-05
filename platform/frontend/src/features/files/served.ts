import { type Operation, useEndpoint } from "@/api/capabilities";

/**
 * `useEndpoint` with the loading state named `pending` (used across the code workspace): screens do
 * not fire requests while the OpenAPI catalog loads; when the catalog cannot be read (`unknown`),
 * requests are tried and report the real outcome.
 */
export type Served = "pending" | "available" | "missing" | "unknown";

export function useServed(operation: Operation): Served {
  const availability = useEndpoint(operation);
  return availability === "loading" ? "pending" : availability;
}

export function canRequest(served: Served): boolean {
  return served === "available" || served === "unknown";
}
