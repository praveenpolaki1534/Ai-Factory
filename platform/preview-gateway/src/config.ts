/**
 * zod-validated configuration (docs/AI_FACTORY/12 §8). Every secret also accepts a `<KEY>_FILE`
 * variant (Docker secrets); setting both is an error. Unknown `AIFP_*` keys produce warnings
 * that name the key only, never its value.
 */
import { readFileSync } from "node:fs";

import { z } from "zod";

export const ENVIRONMENTS = ["local", "ci", "staging", "production"] as const;
export type Environment = (typeof ENVIRONMENTS)[number];

const DEV_PREVIEW_DOMAIN = "preview.localhost:8200";

const PLAIN_KEYS = [
  "AIFP_ENV",
  "AIFP_PREVIEW_GATEWAY_PORT",
  "AIFP_PREVIEW_DOMAIN",
  "AIFP_APP_BASE_URL",
  "AIFP_SANDBOX_RUNNER_ROUTES_URL",
] as const;
const SECRET_KEYS = ["AIFP_PREVIEW_VERIFY_KEYS", "AIFP_SANDBOX_RUNNER_HMAC_SECRET"] as const;
type SecretKey = (typeof SECRET_KEYS)[number];

export const KNOWN_KEYS: ReadonlySet<string> = new Set<string>([
  ...PLAIN_KEYS,
  ...SECRET_KEYS,
  ...SECRET_KEYS.map((key) => `${key}_FILE`),
]);

const schema = z
  .object({
    env: z.enum(ENVIRONMENTS).default("local"),
    port: z.coerce.number().int().min(1).max(65535).default(8200),
    previewDomain: z.string().min(1).optional(),
    appBaseUrl: z.url().optional(),
    sandboxRunnerRoutesUrl: z.url().optional(),
    previewVerifyKeys: z.array(z.string().min(1)).default([]),
    sandboxRunnerHmacSecret: z.string().min(1).optional(),
  })
  .transform((value, ctx) => {
    const devLike = value.env === "local" || value.env === "ci";
    const previewDomain = value.previewDomain ?? (devLike ? DEV_PREVIEW_DOMAIN : undefined);
    if (previewDomain === undefined) {
      ctx.addIssue({
        code: "custom",
        path: ["previewDomain"],
        message: "AIFP_PREVIEW_DOMAIN is required outside local/ci",
      });
      return z.NEVER;
    }
    return { ...value, previewDomain };
  });

export type GatewayConfig = z.output<typeof schema>;

export class ConfigError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ConfigError";
  }
}

export interface LoadedConfig {
  config: GatewayConfig;
  warnings: string[];
}

type Env = Readonly<Record<string, string | undefined>>;
type ReadFile = (path: string) => string;

const defaultReadFile: ReadFile = (path) => readFileSync(path, "utf8");

function nonEmpty(value: string | undefined): string | undefined {
  return value === undefined || value.trim() === "" ? undefined : value;
}

function resolveSecret(env: Env, key: SecretKey, readFile: ReadFile): string | undefined {
  const direct = nonEmpty(env[key]);
  const file = nonEmpty(env[`${key}_FILE`]);
  if (direct !== undefined && file !== undefined) {
    throw new ConfigError(`Both ${key} and ${key}_FILE are set; use only one`);
  }
  if (file !== undefined) {
    try {
      return readFile(file).trim();
    } catch {
      throw new ConfigError(`${key}_FILE points to a file that cannot be read`);
    }
  }
  return direct;
}

export function loadConfig(env: Env, readFile: ReadFile = defaultReadFile): LoadedConfig {
  const warnings = Object.keys(env)
    .filter((key) => key.toUpperCase().startsWith("AIFP_") && !KNOWN_KEYS.has(key.toUpperCase()))
    .sort()
    .map((key) => `Unknown setting ${key} is ignored`);

  const verifyKeys = resolveSecret(env, "AIFP_PREVIEW_VERIFY_KEYS", readFile);
  const parsed = schema.safeParse({
    env: nonEmpty(env.AIFP_ENV),
    port: nonEmpty(env.AIFP_PREVIEW_GATEWAY_PORT),
    previewDomain: nonEmpty(env.AIFP_PREVIEW_DOMAIN),
    appBaseUrl: nonEmpty(env.AIFP_APP_BASE_URL),
    sandboxRunnerRoutesUrl: nonEmpty(env.AIFP_SANDBOX_RUNNER_ROUTES_URL),
    previewVerifyKeys: verifyKeys
      ?.split(",")
      .map((k) => k.trim())
      .filter((k) => k.length > 0),
    sandboxRunnerHmacSecret: resolveSecret(env, "AIFP_SANDBOX_RUNNER_HMAC_SECRET", readFile),
  });
  if (!parsed.success) {
    // Paths only: issue messages never include the rejected (possibly secret) values.
    const problems = parsed.error.issues.map(
      (i) => `${i.path.join(".") || "config"}: ${i.message}`,
    );
    throw new ConfigError(`Invalid preview-gateway configuration: ${problems.join("; ")}`);
  }
  return { config: parsed.data, warnings };
}
