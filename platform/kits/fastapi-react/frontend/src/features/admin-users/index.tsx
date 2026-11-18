import { Users } from 'lucide-react';

import { ADMIN } from '@/app/config';
import { defineFeature, lazyPage } from '@/app/feature';

// Loaded when an administrator first opens it: other people never download its code.
const UsersPage = lazyPage(() => import('./UsersPage'), 'UsersPage');

export default defineFeature({
  key: 'admin-users',
  routes: [{ path: '/admin/users', element: <UsersPage />, roles: [ADMIN] }],
  nav: [{ label: 'Users', path: '/admin/users', icon: Users, roles: [ADMIN], order: 80, section: 'Administration' }],
});
