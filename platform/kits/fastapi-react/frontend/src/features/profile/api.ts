import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/api/client';
import { useAuth } from '@/auth/AuthContext';

/** The signed-in person's account (GET /api/v1/account). */
export interface Account {
  id: string;
  email: string;
  role: string;
  created_at: string;
  last_login_at: string | null;
  full_name: string;
  display_name: string | null;
  job_title: string | null;
  phone: string | null;
  avatar_url: string | null;
  timezone: string | null;
  locale: string | null;
  date_format: string | null;
  number_format: string | null;
  theme: 'light' | 'dark' | 'system';
  density: 'comfortable' | 'compact';
  notifications: { key: string; label: string; description: string; enabled: boolean }[];
}

export type ProfileChanges = Partial<
  Pick<Account, 'full_name' | 'display_name' | 'job_title' | 'phone' | 'timezone' | 'locale' | 'date_format' | 'number_format'>
>;

export interface PreferenceChanges {
  theme?: Account['theme'];
  density?: Account['density'];
  notifications?: Record<string, boolean>;
}

/** A signed-in browser (GET /api/v1/auth/sessions). */
export interface Session {
  id: string;
  started_at: string;
  last_active_at: string;
  expires_at: string;
  ip_address: string | null;
  user_agent: string | null;
  current: boolean;
}

export interface ActivityEvent {
  id: string;
  action: string;
  created_at: string;
  ip_address: string | null;
  user_agent: string | null;
  detail: Record<string, unknown>;
  actor: { id: string; full_name: string } | null;
}

export interface ActivityPage {
  items: ActivityEvent[];
  total: number;
  limit: number;
  offset: number;
}

export const ACCOUNT_KEY = ['account'] as const;

/** The account, shared by the layout (theme, formats, picture) and the account pages. */
export function useAccount() {
  const { user } = useAuth();
  return useQuery({
    queryKey: [...ACCOUNT_KEY, user?.id],
    queryFn: () => api.get<Account>('/account'),
    enabled: Boolean(user),
    staleTime: 5 * 60_000,
  });
}

function useAccountMutation<V>(run: (variables: V) => Promise<Account>) {
  const client = useQueryClient();
  const { user, refresh } = useAuth();
  return useMutation({
    mutationFn: run,
    onSuccess: async (account) => {
      client.setQueryData([...ACCOUNT_KEY, user?.id], account);
      await refresh(); // the top bar shows the new name and picture
    },
  });
}

export function useUpdateProfile() {
  return useAccountMutation((changes: ProfileChanges) => api.patch<Account>('/account/profile', changes));
}

export function useUpdatePreferences() {
  return useAccountMutation((changes: PreferenceChanges) => api.patch<Account>('/account/preferences', changes));
}

export function useUploadAvatar() {
  return useAccountMutation((file: File) => {
    const body = new FormData();
    body.append('file', file);
    return api.put<Account>('/account/avatar', body);
  });
}

export function useRemoveAvatar() {
  return useAccountMutation(() => api.delete<Account>('/account/avatar'));
}

export function useChangePassword() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { current_password: string; new_password: string }) => api.post('/auth/change-password', body),
    onSuccess: () => client.invalidateQueries({ queryKey: ['account-sessions'] }),
  });
}

export function useSessions() {
  return useQuery({ queryKey: ['account-sessions'], queryFn: () => api.get<Session[]>('/auth/sessions') });
}

export function useRevokeSession() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.delete(`/auth/sessions/${id}`),
    onSuccess: () => client.invalidateQueries({ queryKey: ['account-sessions'] }),
  });
}

export function useRevokeOtherSessions() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<{ revoked: number }>('/auth/sessions/revoke-others'),
    onSuccess: () => client.invalidateQueries({ queryKey: ['account-sessions'] }),
  });
}

export function useActivity(page: number, size = 20) {
  return useQuery({
    queryKey: ['account-activity', page, size],
    queryFn: () => api.get<ActivityPage>('/account/activity', { limit: size, offset: (page - 1) * size }),
    placeholderData: (previous) => previous,
  });
}

/** "Chrome on Windows", and whether it is a phone or a tablet, from a User-Agent. */
export function describeAgent(agent: string | null | undefined): { name: string; mobile: boolean } {
  if (!agent) return { name: 'Unknown browser', mobile: false };
  const browser = /Edg\//.test(agent)
    ? 'Edge'
    : /OPR\/|Opera/.test(agent)
      ? 'Opera'
      : /Firefox\//.test(agent)
        ? 'Firefox'
        : /Chrome\/|CriOS/.test(agent)
          ? 'Chrome'
          : /Safari\//.test(agent)
            ? 'Safari'
            : null;
  const os = /iPhone|iPad|iPod/.test(agent)
    ? /iPad/.test(agent)
      ? 'iPad'
      : 'iPhone'
    : /Android/.test(agent)
      ? 'Android'
      : /Windows/.test(agent)
        ? 'Windows'
        : /Mac OS X|Macintosh/.test(agent)
          ? 'macOS'
          : /CrOS/.test(agent)
            ? 'ChromeOS'
            : /Linux/.test(agent)
              ? 'Linux'
              : null;
  const name = browser && os ? `${browser} on ${os}` : (browser ?? os ?? agent.split(/[\s/]/)[0] ?? 'Unknown browser');
  return { name, mobile: /Mobile|iPhone|Android|iPad/.test(agent) };
}
