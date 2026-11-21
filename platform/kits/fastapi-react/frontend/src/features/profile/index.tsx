import { defineFeature, lazyPage } from '@/app/feature';

const AccountPage = lazyPage(() => import('./AccountPage'), 'AccountPage');

// The account area: reached from the user menu in the top bar and the command menu (Ctrl+K),
// so it has no sidebar entry. /profile is the Profile tab; the others are /profile/<tab>.
export default defineFeature({
  key: 'profile',
  routes: [
    { path: '/profile', element: <AccountPage /> },
    { path: '/profile/:tab', element: <AccountPage /> },
  ],
});
