import clsx from 'clsx';
import { LogOut, Menu as MenuIcon, Moon, Sun } from 'lucide-react';
import { Suspense, useEffect, useMemo, useState } from 'react';
import { Outlet, useLocation } from 'react-router-dom';

import { apiAssetUrl } from '@/api/client';
import { APP_LOGO, APP_NAME, roleLabel } from '@/app/config';
import type { FeatureNavItem } from '@/app/feature';
import { navFor } from '@/app/features';
import { applyDensity, applyTheme, resolveTheme, storedDensity, storedTheme, type Theme } from '@/app/theme';
import { useAuth } from '@/auth/AuthContext';
import {
  Avatar,
  Badge,
  Brand,
  CommandMenu,
  CommandMenuButton,
  FormatProvider,
  IconButton,
  Menu,
  MenuHeader,
  MenuItem,
  MenuSeparator,
  NavGroup,
  NavItem,
  Sidebar,
  Spinner,
  type CommandItem,
} from '@/components';
import { useAccount, useUpdatePreferences } from '@/features/profile/api';
import { ACCOUNT_TABS } from '@/features/profile/tabs';

function groups(items: FeatureNavItem[]): [string, FeatureNavItem[]][] {
  const out = new Map<string, FeatureNavItem[]>();
  for (const item of items) {
    const section = item.section ?? '';
    out.set(section, [...(out.get(section) ?? []), item]);
  }
  return [...out.entries()];
}

/**
 * The signed-in layout: the sidebar with every feature's entries, the top bar (quick navigation
 * with Ctrl+K, the theme switch, the account menu) and the page. The account's preferences
 * apply here: theme, density, and the date and number formats of every page (FormatProvider).
 */
export function AppShell() {
  const { user, logout } = useAuth();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const [commands, setCommands] = useState(false);
  const [theme, setTheme] = useState<Theme>(() => storedTheme());
  const account = useAccount().data;
  const savePreferences = useUpdatePreferences();

  useEffect(() => applyTheme(theme), [theme]);
  useEffect(() => setOpen(false), [location.pathname]);
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && setOpen(false);
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open]);

  // The account's theme wins over this browser's last one; "system" follows the device.
  const preference = account?.theme;
  useEffect(() => {
    if (!preference) return undefined;
    setTheme(resolveTheme(preference));
    if (preference !== 'system' || typeof window.matchMedia !== 'function') return undefined;
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const follow = () => setTheme(media.matches ? 'dark' : 'light');
    media.addEventListener?.('change', follow);
    return () => media.removeEventListener?.('change', follow);
  }, [preference]);
  useEffect(() => applyDensity(account?.density ?? storedDensity()), [account?.density]);

  function toggleTheme() {
    const next = theme === 'dark' ? 'light' : 'dark';
    setTheme(next);
    // Remembered on the account too, quietly: a failure leaves this browser's choice.
    if (account) savePreferences.mutate({ theme: next }, { onError: () => undefined });
  }

  const items = navFor(user?.role);
  const name = account?.display_name || user?.full_name || '';
  const commandItems = useMemo<CommandItem[]>(
    () => [
      ...items.map((item) => ({ key: `nav:${item.path}`, label: item.label, icon: item.icon, to: item.path, group: item.section ?? 'Go to' })),
      ...ACCOUNT_TABS.map((tab) => ({
        key: `account:${tab.key}`,
        label: tab.key === 'profile' ? 'Your profile' : tab.label,
        icon: tab.icon,
        to: tab.path,
        group: 'Your account',
        keywords: [tab.description],
      })),
      {
        key: 'theme',
        label: theme === 'dark' ? 'Use the light theme' : 'Use the dark theme',
        icon: theme === 'dark' ? Sun : Moon,
        group: 'Actions',
        onSelect: toggleTheme,
      },
      { key: 'sign-out', label: 'Sign out', icon: LogOut, group: 'Actions', onSelect: logout },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [items.length, user?.role, theme, account?.theme],
  );

  return (
    <div className={clsx('shell', open && 'shell-open')}>
      <Sidebar brand={<Brand name={APP_NAME} logo={APP_LOGO} />}>
        {groups(items).map(([section, entries]) => (
          <NavGroup key={section || 'main'} label={section || undefined}>
            {entries.map(({ path, label, icon }) => (
              <NavItem key={path} to={path} label={label} icon={icon} />
            ))}
          </NavGroup>
        ))}
      </Sidebar>
      {open ? (
        // The drawer's backdrop: a click closes the menu (Escape and the links do too).
        <div className="scrim" aria-hidden onClick={() => setOpen(false)} />
      ) : null}
      <div className="main">
        <header className="topbar">
          <IconButton icon={MenuIcon} label="Open the menu" className="menu-button" onClick={() => setOpen(true)} />
          <CommandMenuButton onClick={() => setCommands(true)} />
          <div className="topbar-spacer" />
          <IconButton
            icon={theme === 'dark' ? Sun : Moon}
            label={theme === 'dark' ? 'Use the light theme' : 'Use the dark theme'}
            onClick={toggleTheme}
          />
          {user ? (
            <Menu
              label="Your account"
              triggerClassName="user-button"
              trigger={
                <>
                  <Avatar name={name} src={apiAssetUrl(account?.avatar_url)} size={30} />
                  <span className="user-name">{name}</span>
                </>
              }
            >
              <MenuHeader>
                <strong>{user.full_name}</strong>
                <span>{user.email}</span>
                <Badge tone="info">{roleLabel(user.role)}</Badge>
              </MenuHeader>
              {ACCOUNT_TABS.slice(0, 3).map((tab) => (
                <MenuItem key={tab.key} icon={tab.icon} to={tab.path}>
                  {tab.key === 'profile' ? 'Your profile' : tab.label}
                </MenuItem>
              ))}
              <MenuSeparator />
              <MenuItem icon={LogOut} onSelect={logout}>
                Sign out
              </MenuItem>
            </Menu>
          ) : null}
        </header>
        <main className="content">
          <FormatProvider
            value={{
              locale: account?.locale,
              timeZone: account?.timezone,
              dateFormat: account?.date_format,
              numberFormat: account?.number_format,
            }}
          >
            {/* Pages declared with lazyPage() load here on first use. */}
            <Suspense
              fallback={
                <div className="page-loading">
                  <Spinner label="Loading the page" />
                </div>
              }
            >
              <Outlet />
            </Suspense>
          </FormatProvider>
        </main>
      </div>
      <CommandMenu items={commandItems} open={commands} onOpenChange={setCommands} />
    </div>
  );
}
