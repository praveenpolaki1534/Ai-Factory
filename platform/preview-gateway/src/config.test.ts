import { describe, expect, it } from "vitest";

import { ConfigError, loadConfig } from "./config.js";

const noFiles = (path: string): string => {
  throw new Error(`unexpected read of ${path}`);
};

describe("loadConfig", () => {
  it("applies local defaults", () => {
    const { config, warnings } = loadConfig({}, noFiles);
    expect(config).toEqual({
      env: "local",
      port: 8200,
      previewDomain: "preview.localhost:8200",
      previewVerifyKeys: [],
    });
    expect(warnings).toEqual([]);
  });

  it("parses all keys", () => {
    const { config } = loadConfig(
      {
        AIFP_ENV: "ci",
        AIFP_PREVIEW_GATEWAY_PORT: "9200",
        AIFP_PREVIEW_DOMAIN: "preview.example.test",
        AIFP_APP_BASE_URL: "http://localhost:5173",
        AIFP_SANDBOX_RUNNER_ROUTES_URL: "http://sandbox-runner:8100/internal/routes",
        AIFP_PREVIEW_VERIFY_KEYS: "key-a, key-b,,",
        AIFP_SANDBOX_RUNNER_HMAC_SECRET: "hmac",
      },
      noFiles,
    );
    expect(config.port).toBe(9200);
    expect(config.previewDomain).toBe("preview.example.test");
    expect(config.previewVerifyKeys).toEqual(["key-a", "key-b"]);
    expect(config.sandboxRunnerHmacSecret).toBe("hmac");
  });

  it.each(["0", "70000", "abc", "80.5"])("rejects invalid port %s", (port) => {
    expect(() => loadConfig({ AIFP_PREVIEW_GATEWAY_PORT: port }, noFiles)).toThrow(ConfigError);
  });

  it("rejects an unknown environment", () => {
    expect(() => loadConfig({ AIFP_ENV: "prod" }, noFiles)).toThrow(/env/);
  });

  it("requires a preview domain outside local/ci", () => {
    expect(() => loadConfig({ AIFP_ENV: "production" }, noFiles)).toThrow(
      /AIFP_PREVIEW_DOMAIN is required/,
    );
  });

  it("reads secrets from _FILE variants", () => {
    const files: Record<string, string> = { "/run/secrets/hmac": "from-file\n" };
    const { config } = loadConfig(
      { AIFP_SANDBOX_RUNNER_HMAC_SECRET_FILE: "/run/secrets/hmac" },
      (path) => files[path] ?? "",
    );
    expect(config.sandboxRunnerHmacSecret).toBe("from-file");
  });

  it("refuses a secret and its _FILE variant together", () => {
    expect(() =>
      loadConfig(
        {
          AIFP_SANDBOX_RUNNER_HMAC_SECRET: "a",
          AIFP_SANDBOX_RUNNER_HMAC_SECRET_FILE: "/run/secrets/hmac",
        },
        noFiles,
      ),
    ).toThrow(/Both AIFP_SANDBOX_RUNNER_HMAC_SECRET and AIFP_SANDBOX_RUNNER_HMAC_SECRET_FILE/);
  });

  it("reports an unreadable secret file without its path contents", () => {
    expect(() =>
      loadConfig({ AIFP_PREVIEW_VERIFY_KEYS_FILE: "/missing" }, () => {
        throw new Error("ENOENT");
      }),
    ).toThrow("AIFP_PREVIEW_VERIFY_KEYS_FILE points to a file that cannot be read");
  });

  it("warns about unknown AIFP_ keys by name only", () => {
    const { warnings } = loadConfig(
      { AIFP_TYPO: "super-secret-value", AIFP_ENV: "local", PATH: "/bin" },
      noFiles,
    );
    expect(warnings).toEqual(["Unknown setting AIFP_TYPO is ignored"]);
    expect(warnings.join(" ")).not.toContain("super-secret-value");
  });

  it("never echoes rejected values in errors", () => {
    expect(() => loadConfig({ AIFP_APP_BASE_URL: "not a url secret-ish" }, noFiles)).toThrow(
      expect.objectContaining({ message: expect.not.stringContaining("secret-ish") as string }),
    );
  });
});
