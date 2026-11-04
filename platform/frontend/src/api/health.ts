import { ApiError, fetchJson, isRecord } from "@/api/client";
import type { components } from "@/api/schema.gen";

type Schemas = components["schemas"];

/**
 * Response types come from the backend OpenAPI document (`npm run gen:api`). Enum-like fields are
 * widened to `string` because clients must tolerate unknown enum values (13 §1.1).
 */
export type Health = Omit<Schemas["HealthResponse"], "status" | "service"> & {
  status: string;
  service: string;
};
export type ReadinessCheck = Omit<Schemas["CheckStatus"], "status"> & { status: string };
export interface Readiness {
  status: string;
  checks: Record<string, ReadinessCheck>;
}

function isHealth(body: unknown): body is Health {
  return (
    isRecord(body) &&
    typeof body.status === "string" &&
    typeof body.service === "string" &&
    typeof body.version === "string"
  );
}

function isReadinessCheck(value: unknown): value is ReadinessCheck {
  return (
    isRecord(value) &&
    typeof value.status === "string" &&
    (value.detail === null || typeof value.detail === "string")
  );
}

function isReadiness(body: unknown): body is Readiness {
  return (
    isRecord(body) &&
    typeof body.status === "string" &&
    isRecord(body.checks) &&
    Object.values(body.checks).every(isReadinessCheck)
  );
}

export async function getHealth(signal?: AbortSignal): Promise<Health> {
  const { status, body } = await fetchJson("/healthz", signal);
  if (status === 200 && isHealth(body)) {
    return body;
  }
  throw new ApiError(`Unexpected response from /healthz (HTTP ${String(status)})`, status, body);
}

/** `/readyz` answers 200 when ready and 503 with the same body shape when not. */
export async function getReadiness(signal?: AbortSignal): Promise<Readiness> {
  const { status, body } = await fetchJson("/readyz", signal);
  if ((status === 200 || status === 503) && isReadiness(body)) {
    return body;
  }
  throw new ApiError(`Unexpected response from /readyz (HTTP ${String(status)})`, status, body);
}
