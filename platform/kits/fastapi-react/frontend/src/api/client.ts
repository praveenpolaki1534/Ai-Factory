/**
 * The API client. Paths are relative to /api/v1:
 *
 *   const page = await api.get<UserPage>('/users', { search, page: 1 });
 *   await api.post('/courses', { title });
 *
 * The session is two tokens (see app/modules/auth/router.py). The access token lives in this
 * module's memory only, never in localStorage, so no injected script can read it; it is sent with
 * every request and lasts minutes. The refresh token is an HttpOnly cookie the browser sends to
 * the /auth routes only: a 401 trades it for a new access token once and retries the request, and
 * a reload or a new tab restores the session the same way (`refreshSession`).
 */

const BASE = (import.meta.env.VITE_API_URL ?? '').replace(/\/+$/, '');
export const API_PREFIX = '/api/v1';
/** Required by the routes the refresh cookie authenticates: another site's page cannot add it. */
const CSRF = { 'X-Requested-With': 'XMLHttpRequest' };
/** Routes that open or close the session: a 401 there is the answer, not an expired token. */
const SESSION_ROUTES: ReadonlySet<string> = new Set([
  '/auth/login',
  '/auth/register',
  '/auth/refresh',
  '/auth/logout',
]);
/** Another tab refreshed with the same cookie a moment earlier: ask again after this pause. */
const RACE_RETRY_MS = 250;

export type Query = Record<string, string | number | boolean | null | undefined>;

export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

/** What the session routes answer. */
export interface SessionOut<U = unknown> {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: U;
}

let token: string | null = null;
let onUnauthorized: (() => void) | null = null;
let refreshing: Promise<SessionOut | null> | null = null;

export function getToken(): string | null {
  return token;
}

/** Keep the access token for the next requests (null: signed out). Memory only. */
export function setToken(value: string | null): void {
  token = value;
}

/** Called when the API refuses the session and no refresh helps (signed out, expired). */
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  onUnauthorized = handler;
}

/** A readable message from a FastAPI error body: `{"detail": "..."}` or validation errors. */
export function errorMessage(detail: unknown, fallback: string): string {
  if (detail && typeof detail === 'object' && 'detail' in detail) {
    const inner = (detail as { detail: unknown }).detail;
    if (typeof inner === 'string') return inner;
    if (Array.isArray(inner) && inner.length > 0) {
      const first = inner[0] as { loc?: unknown[]; msg?: string };
      const field = first.loc?.filter((part) => part !== 'body').join('.');
      return field ? `${field}: ${first.msg ?? 'invalid'}` : (first.msg ?? fallback);
    }
  }
  return fallback;
}

function url(path: string, query?: Query): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined && value !== null && value !== '') params.set(key, String(value));
  }
  const search = params.toString();
  return `${BASE}${API_PREFIX}${path}${search ? `?${search}` : ''}`;
}

function pause(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function askForSession(): Promise<SessionOut | null> {
  for (let attempt = 1; attempt <= 2; attempt += 1) {
    let response: Response;
    try {
      response = await fetch(url('/auth/refresh'), {
        method: 'POST',
        credentials: 'include',
        headers: { Accept: 'application/json', ...CSRF },
      });
    } catch {
      return null; // offline: the session is not over, but there is none to use now
    }
    if (response.status === 409 && attempt === 1) {
      await pause(RACE_RETRY_MS);
      continue;
    }
    if (!response.ok) {
      token = null;
      return null;
    }
    const session = (await response.json()) as SessionOut;
    token = session.access_token;
    return session;
  }
  return null;
}

/**
 * Trade the refresh cookie for a new access token. Calls made while one is on its way share it,
 * so a page that fires many requests at once spends the cookie once. Resolves to the new session,
 * or null when there is none (never signed in, signed out, expired or revoked).
 */
export function refreshSession<U = unknown>(): Promise<SessionOut<U> | null> {
  refreshing ??= askForSession().finally(() => {
    refreshing = null;
  });
  return refreshing as Promise<SessionOut<U> | null>;
}

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  query?: Query,
  retried = false,
): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  let payload: BodyInit | undefined;
  if (body instanceof FormData) {
    payload = body;
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }
  const auth = path.startsWith('/auth/');
  if (auth) Object.assign(headers, CSRF);
  if (token) headers.Authorization = `Bearer ${token}`;

  let response: Response;
  try {
    response = await fetch(url(path, query), {
      method,
      headers,
      body: payload,
      // The refresh cookie belongs to the /auth routes (also on another origin, VITE_API_URL).
      credentials: auth ? 'include' : 'same-origin',
    });
  } catch {
    throw new ApiError(0, 'The server cannot be reached. Check your connection and try again.');
  }
  if (response.status === 401 && !retried && !SESSION_ROUTES.has(path)) {
    // The access token lasts minutes: trade the cookie for a new one, once, and ask again.
    if (await refreshSession()) return request<T>(method, path, body, query, true);
    token = null;
    onUnauthorized?.();
  }
  const type = response.headers.get('content-type') ?? '';
  const data: unknown =
    response.status === 204 ? undefined : type.includes('json') ? await response.json() : await response.text();
  if (!response.ok) {
    throw new ApiError(response.status, errorMessage(data, `Request failed (${response.status})`), data);
  }
  return data as T;
}

/**
 * The address of a file the API serves (a profile picture's `avatar_url`, "/api/v1/..."), on the
 * API's origin when VITE_API_URL points elsewhere. Absolute URLs (S3) are kept as they are.
 */
export function apiAssetUrl(path: string | null | undefined): string | null {
  if (!path) return null;
  return /^[a-z][a-z0-9+.-]*:/i.test(path) ? path : `${BASE}${path}`;
}

export const api = {
  get: <T>(path: string, query?: Query) => request<T>('GET', path, undefined, query),
  post: <T = void>(path: string, body?: unknown) => request<T>('POST', path, body),
  put: <T = void>(path: string, body?: unknown) => request<T>('PUT', path, body),
  patch: <T = void>(path: string, body?: unknown) => request<T>('PATCH', path, body),
  delete: <T = void>(path: string) => request<T>('DELETE', path),
};
