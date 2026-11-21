import { History, Settings2, ShieldCheck, UserRound, type LucideIcon } from 'lucide-react';

/** The account area's sections, each at its own path (the layout's menus link to them). */
export const ACCOUNT_TABS: { key: string; label: string; icon: LucideIcon; path: string; description: string }[] = [
  { key: 'profile', label: 'Profile', icon: UserRound, path: '/profile', description: 'Your photo, name, contact details and formats.' },
  { key: 'preferences', label: 'Preferences', icon: Settings2, path: '/profile/preferences', description: 'Theme, density and email notifications.' },
  { key: 'security', label: 'Security', icon: ShieldCheck, path: '/profile/security', description: 'Password and where you are signed in.' },
  { key: 'activity', label: 'Activity', icon: History, path: '/profile/activity', description: 'Recent sign-ins and changes to your account.' },
];
