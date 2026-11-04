import { readFileSync } from "node:fs";

import { ConfigError, loadConfig } from "./config.js";
import { log } from "./log.js";
import { createServer } from "./server.js";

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
  const server = createServer({ version });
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
