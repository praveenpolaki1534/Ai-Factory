import { readFileSync } from "node:fs";

import { ConfigError, loadConfig } from "./config.js";
import { log } from "./log.js";
import { RouteSource } from "./routes.js";
import { createServer, type PreviewOptions } from "./server.js";
import { loadVerifyKeys } from "./token.js";

const SHUTDOWN_GRACE_MS = 10_000;

function packageVersion(): string {
  const raw = readFileSync(new URL("../package.json", import.meta.url), "utf8");
  const parsed = JSON.parse(raw) as { version?: unknown };
  return typeof parsed.version === "string" ? parsed.version : "unknown";
}

function main(): void {
  let loaded;
  try {
    loaded = loadConfig(process.env);
  } catch (error) {
    if (error instanceof ConfigError) {
      log("error", "config.invalid", { message: error.message });
      process.exit(1);
    }
    throw error;
  }
  const { config, warnings } = loaded;
  for (const warning of warnings) {
    log("warn", "config.unknown_key", { message: warning });
  }

  const version = packageVersion();
  // Routing needs all three: where to ask for routes, the key to sign the question with, and
  // the public keys the api signs preview tokens with. Without them only /healthz answers.
  let preview: PreviewOptions | undefined;
  if (
    config.sandboxRunnerRoutesUrl !== undefined &&
    config.sandboxRunnerHmacSecret !== undefined &&
    config.previewVerifyKeys.length > 0
  ) {
    preview = {
      domain: config.previewDomain,
      appBaseUrl: config.appBaseUrl,
      routes: new RouteSource(config.sandboxRunnerRoutesUrl, config.sandboxRunnerHmacSecret),
      verifyKeys: loadVerifyKeys(config.previewVerifyKeys),
    };
  } else {
    log("warn", "gateway.routing_disabled", {
      message:
        "Set AIFP_SANDBOX_RUNNER_ROUTES_URL, AIFP_SANDBOX_RUNNER_HMAC_SECRET and AIFP_PREVIEW_VERIFY_KEYS to serve previews",
    });
  }
  const server = createServer(preview === undefined ? { version } : { version, preview });
  server.listen(config.port, "0.0.0.0", () => {
    log("info", "gateway.listening", { port: config.port, env: config.env, version });
  });

  const shutdown = (signal: string) => {
    log("info", "gateway.shutdown", { signal });
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(1), SHUTDOWN_GRACE_MS).unref();
  };
  process.once("SIGTERM", () => {
    shutdown("SIGTERM");
  });
  process.once("SIGINT", () => {
    shutdown("SIGINT");
  });
}

main();
