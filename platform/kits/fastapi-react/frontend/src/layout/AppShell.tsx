import clsx from 'clsx';
import { LogOut, Menu as MenuIcon, Moon, Sun, UserRound } from 'lucide-react';
import { Suspense, useEffect, useState } from 'react';
import { Outlet, useLocation } from 'react-router-dom';

import { APP_LOGO, APP_NAME, roleLabel } from '@/app/config';
import type { FeatureNavItem } from '@/app/feature';
import { navFor } from '@/app/features';
import { applyTheme, storedTheme, type Theme } from '@/app/theme';
import { useAuth } from '@/auth/AuthContext';
import { Avatar, Badge, Brand, IconButton, Menu, MenuHeader, MenuItem, NavGroup, NavItem, Sidebar, Spinner } from '@/components';

function groups(items: FeatureNavItem[]): [string, FeatureNavItem[]][] {
  const out = new Map<string, FeatureNavItem[]>();
  for (const item of items) {
    const section = item.section ?? '';
    out.set(section, [...(out.get(section) ?? []), item]);
  }
  return [...out.entries()];
}

/** The signed-in layout: the sidebar with every feature's entries, the top bar and the page. */
export function AppShell() {
  const { user, logout } = useAuth();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const [theme, setTheme] = useState<Theme>(() => storedTheme());

  useEffect(() => applyTheme(theme), [theme]);
  useEffect(() => setOpen(false), [location.pathname]);
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && setOpen(false);
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open]);

  const items = navFor(user?.role);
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
          <div className="topbar-spacer" />
          <IconButton
            icon={theme === 'dark' ? Sun : Moon}
            label={theme === 'dark' ? 'Use the light theme' : 'Use the dark theme'}
            onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
          />
          {user ? (
            <Menu
              label="Your account"
              triggerClassName="user-button"
              trigger={
                <>
                  <Avatar name={user.full_name} size={30} />
                  <span className="user-name">{user.full_name}</span>
                </>
              }
            >
              <MenuHeader>
                <strong>{user.full_name}</strong>
                <span>{user.email}</span>
                <Badge tone="info">{roleLabel(user.role)}</Badge>
              </MenuHeader>
              <MenuItem icon={UserRound} to="/profile">
                Profile
              </MenuItem>
              <MenuItem icon={LogOut} onSelect={logout}>
                Sign out
              </MenuItem>
            </Menu>
          ) : null}
        </header>
        <main className="content">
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
        </main>
      </div>
    </div>
  );
}
