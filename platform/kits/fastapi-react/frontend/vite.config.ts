import { fileURLToPath, URL } from 'node:url';

import react from '@vitejs/plugin-react';
import { loadEnv } from 'vite';
import { defineConfig } from 'vitest/config';

// The app calls `${VITE_API_URL}/api/v1/...`. With VITE_API_URL empty it calls its own origin,
// and in development `/api` is proxied to the backend (VITE_PROXY_TARGET, default port 8000).
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const proxy = {
    '/api': { target: env.VITE_PROXY_TARGET || 'http://127.0.0.1:8000', changeOrigin: true },
  };
  return {
    plugins: [react()],
    resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
    server: { proxy },
    preview: { proxy },
    test: {
      environment: 'jsdom',
      globals: true,
      setupFiles: ['./src/setupTests.ts'],
      css: false,
      include: ['src/**/*.{test,spec}.{ts,tsx}'],
      // Room for a busy build sandbox (see setupTests.ts).
      testTimeout: 20000,
    },
  };
});
