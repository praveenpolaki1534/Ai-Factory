import { LayoutDashboard } from 'lucide-react';

import { defineFeature } from '@/app/feature';

import { DashboardPage } from './DashboardPage';

export default defineFeature({
  key: 'dashboard',
  routes: [{ path: '/', element: <DashboardPage /> }],
  nav: [{ label: 'Dashboard', path: '/', icon: LayoutDashboard, order: 0 }],
});
