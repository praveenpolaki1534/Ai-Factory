/**
 * Test helpers for every feature:
 *
 *   mockApi({ 'GET /courses': { items: [...] }, 'POST /courses': (body) => ({ id: '1', ...body }) });
 *   renderApp(<App />, { route: '/courses', token: 'token' });
 *
 * `mockApi` answers fetch by "METHOD /path" (the path after /api/v1, without the query string);
 * a handler gets the parsed JSON body; return a Response for another status.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import type { ReactElement } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { vi } from 'vitest';

import { setToken } from '@/api/client';
import { AuthProvider } from '@/auth/AuthContext';
import { ToastProvider } from '@/components';

type Handler = unknown | ((body: unknown) => unknown);

export function json(body: unknown, status = 200): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

export function mockApi(routes: Record<string, Handler>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    const method = (init?.method ?? 'GET').toUpperCase();
    const key = `${method} ${url.pathname.replace(/^\/api\/v1/, '')}`;
    if (!(key in routes)) return json({ detail: `No mock for ${key}` }, 404);
    const handler = routes[key];
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined;
    const result = typeof handler === 'function' ? await (handler as (b: unknown) => unknown)(body) : handler;
    return result instanceof Response ? result : json(result);
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

export function renderApp(ui: ReactElement, { route = '/', token }: { route?: string; token?: string } = {}) {
  setToken(token ?? null);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <ToastProvider>
          <AuthProvider>{ui}</AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

export const ADMIN_USER = {
  id: '00000000-0000-4000-8000-000000000001',
  email: 'ada@example.com',
  full_name: 'Ada Lovelace',
  role: 'admin',
  is_active: true,
  created_at: '2026-01-05T10:00:00Z',
  last_login_at: '2026-02-01T09:30:00Z',
};
