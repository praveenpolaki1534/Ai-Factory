import { api, ApiError, getToken, refreshSession, setToken, setUnauthorizedHandler } from '@/api/client';
import { ADMIN_USER, json, mockApi } from '@/test/utils';

const SESSION = { access_token: 'fresh', token_type: 'bearer', expires_in: 900, user: ADMIN_USER };

function authorization(call: unknown[]): string | undefined {
  const init = call[1] as RequestInit | undefined;
  return (init?.headers as Record<string, string> | undefined)?.Authorization;
}

describe('the session', () => {
  beforeEach(() => {
    setToken(null);
    setUnauthorizedHandler(null);
  });

  it('keeps the access token in memory, never in storage', () => {
    const stored = vi.spyOn(Storage.prototype, 'setItem');
    setToken('secret');
    expect(getToken()).toBe('secret');
    expect(stored).not.toHaveBeenCalled();
    expect(window.localStorage.length).toBe(0);
  });

  it('trades the refresh cookie for a new token once and asks again', async () => {
    let calls = 0;
    const fetchMock = mockApi({
      'GET /courses': () => (++calls === 1 ? json({ detail: 'expired' }, 401) : { items: [] }),
      'POST /auth/refresh': SESSION,
    });
    setToken('stale');
    await expect(api.get('/courses')).resolves.toEqual({ items: [] });
    const refresh = fetchMock.mock.calls.filter((c) => String(c[0]).endsWith('/auth/refresh'));
    expect(refresh).toHaveLength(1);
    const init = refresh[0]?.[1] as RequestInit;
    expect(init.credentials).toBe('include');
    expect((init.headers as Record<string, string>)['X-Requested-With']).toBe('XMLHttpRequest');
    const retried = fetchMock.mock.calls.filter((c) => String(c[0]).endsWith('/courses'));
    expect(retried.map(authorization)).toEqual(['Bearer stale', 'Bearer fresh']);
  });

  it('shares one refresh between requests that expire together', async () => {
    const seen = new Map<string, number>();
    const expiresOnce = (key: string) => () => {
      const n = (seen.get(key) ?? 0) + 1;
      seen.set(key, n);
      return n === 1 ? json({ detail: 'expired' }, 401) : { key };
    };
    const fetchMock = mockApi({
      'GET /courses': expiresOnce('courses'),
      'GET /users': expiresOnce('users'),
      'POST /auth/refresh': SESSION,
    });
    setToken('stale');
    await Promise.all([api.get('/courses'), api.get('/users')]);
    expect(fetchMock.mock.calls.filter((c) => String(c[0]).endsWith('/auth/refresh'))).toHaveLength(1);
  });

  it('asks again when another tab refreshed at the same moment', async () => {
    let calls = 0;
    mockApi({
      'POST /auth/refresh': () => (++calls === 1 ? json({ detail: 'try again' }, 409) : SESSION),
    });
    await expect(refreshSession()).resolves.toMatchObject({ access_token: 'fresh' });
    expect(calls).toBe(2);
  });

  it('signs the person out when the session cannot be refreshed', async () => {
    const signedOut = vi.fn();
    setUnauthorizedHandler(signedOut);
    mockApi({
      'GET /courses': json({ detail: 'expired' }, 401),
      'POST /auth/refresh': json({ detail: 'The session has expired; sign in again' }, 401),
    });
    setToken('stale');
    await expect(api.get('/courses')).rejects.toBeInstanceOf(ApiError);
    expect(signedOut).toHaveBeenCalledTimes(1);
    expect(getToken()).toBeNull();
  });

  it('does not refresh when a sign-in is refused', async () => {
    const fetchMock = mockApi({ 'POST /auth/login': json({ detail: 'Wrong email or password' }, 401) });
    await expect(api.post('/auth/login', { email: 'a@b.c', password: 'x' })).rejects.toThrow(
      'Wrong email or password',
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
