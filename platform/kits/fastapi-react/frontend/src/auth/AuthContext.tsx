import { useQueryClient } from '@tanstack/react-query';
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';

import { api, getToken, refreshSession, type SessionOut, setToken, setUnauthorizedHandler } from '@/api/client';

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: string;
  is_active: boolean;
  created_at: string;
  last_login_at?: string | null;
}

type TokenOut = SessionOut<User>;

interface AuthState {
  user: User | null;
  /** True while the session is being restored (the refresh cookie traded for a token). */
  loading: boolean;
  login: (email: string, password: string) => Promise<User>;
  register: (fullName: string, email: string, password: string) => Promise<User>;
  logout: () => void;
  /** Reload the signed-in user (after a profile change). */
  refresh: () => Promise<void>;
  hasRole: (...roles: string[]) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const queryClient = useQueryClient();

  // Signing out ends the session on the server (the refresh cookie is revoked and deleted) and
  // forgets every cached answer: on a shared computer the next person must not see the previous
  // one's data, even for a moment.
  const logout = useCallback(() => {
    void api.post('/auth/logout').catch(() => undefined);
    setToken(null);
    setUser(null);
    queryClient.clear();
  }, [queryClient]);

  const refresh = useCallback(async () => {
    if (!getToken()) return;
    setUser(await api.get<User>('/auth/me'));
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setUser(null);
      queryClient.clear();
    });
    // No token survives a reload: the refresh cookie, if the browser has one, restores the
    // session (a token set before, as in tests, is checked instead).
    let current = true;
    const restore = getToken()
      ? api.get<User>('/auth/me')
      : refreshSession<User>().then((session) => session?.user ?? null);
    restore
      .then((restored) => {
        if (current) setUser(restored);
      })
      .catch(() => {
        if (current) setUser(null);
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
      setUnauthorizedHandler(null);
    };
  }, [queryClient]);

  const signIn = useCallback((result: TokenOut) => {
    setToken(result.access_token);
    setUser(result.user);
    return result.user;
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      user,
      loading,
      login: async (email, password) => signIn(await api.post<TokenOut>('/auth/login', { email, password })),
      register: async (fullName, email, password) =>
        signIn(await api.post<TokenOut>('/auth/register', { full_name: fullName, email, password })),
      logout,
      refresh,
      hasRole: (...roles) => user !== null && roles.includes(user.role),
    }),
    [user, loading, signIn, logout, refresh],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const state = useContext(AuthContext);
  if (!state) throw new Error('useAuth needs an AuthProvider');
  return state;
}
