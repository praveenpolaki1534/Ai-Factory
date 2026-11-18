import { defineFeature, lazyPage } from '@/app/feature';

const ProfilePage = lazyPage(() => import('./ProfilePage'), 'ProfilePage');

// Reached from the user menu in the top bar, so it has no sidebar entry.
export default defineFeature({
  key: 'profile',
  routes: [{ path: '/profile', element: <ProfilePage /> }],
});
