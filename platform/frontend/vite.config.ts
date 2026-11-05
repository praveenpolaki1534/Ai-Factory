/// <reference types="vitest/config" />
import path from "node:path";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The browser only ever talks to its own origin (09 SC-05): Vite proxies API paths to `api`.
// In Docker Compose the target is http://api:8000 (12 §5.2).
const apiTarget = process.env.VITE_API_PROXY_TARGET ?? "http://localhost:8000";
const proxiedPaths = ["/api", "/healthz", "/readyz"];

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": path.resolve(import.meta.dirname, "src") },
  },
  server: {
    port: 5173,
    strictPort: true,
    // `/api` also carries the sandbox terminal WebSocket (13 §4).
    proxy: Object.fromEntries(
      proxiedPaths.map((p) => [p, { target: apiTarget, ...(p === "/api" ? { ws: true } : {}) }]),
    ),
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    testTimeout: 20_000, // page tests render the whole router; slow machines need headroom
    include: ["src/**/*.test.{ts,tsx}"],
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/*.test.{ts,tsx}", "src/test/**", "src/main.tsx", "src/api/schema.gen.ts"],
    },
  },
});
