import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/api/client';
import type { User } from '@/auth/AuthContext';

export interface UserPage {
  items: User[];
  total: number;
  page: number;
  size: number;
}

export interface UserFilters {
  search: string;
  role: string;
  page: number;
  size: number;
}

export interface NewUser {
  email: string;
  full_name: string;
  password: string;
  role: string;
}

export interface UserChanges {
  full_name?: string;
  role?: string;
  is_active?: boolean;
}

const KEY = ['admin-users'] as const;

export function useUsers(filters: UserFilters) {
  return useQuery({
    queryKey: [...KEY, filters],
    queryFn: () => api.get<UserPage>('/users', { ...filters }),
    placeholderData: (previous) => previous,
  });
}

export function useCreateUser() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: NewUser) => api.post<User>('/users', body),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  });
}

export function useUpdateUser() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, changes }: { id: string; changes: UserChanges }) => api.patch<User>(`/users/${id}`, changes),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  });
}
