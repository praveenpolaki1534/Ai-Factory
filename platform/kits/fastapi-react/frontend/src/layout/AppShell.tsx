import clsx from 'clsx';
import { LogOut, Menu, Moon, Sun, UserRound } from 'lucide-react';
import { Suspense, useEffect, useState } from 'react';
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom';

import { APP_LOGO, APP_NAME, roleLabel } from '@/app/config';
import type { FeatureNavItem } from '@/app/feature';
import { navFor } from '@/app/features';
import { applyTheme, storedTheme, type Theme } from '@/app/theme';
import { useAuth } from '@/auth/AuthContext';
import { Avatar, Badge, Spinner } from '@/components';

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
  const [menu, setMenu] = useState(false);
  const [theme, setTheme] = useState<Theme>(() => storedTheme());

  useEffect(() => applyTheme(theme), [theme]);
  useEffect(() => {
    setOpen(false);
    setMenu(false);
  }, [location.pathname]);

  const items = navFor(user?.role);
  return (
    <div className={clsx('shell', open && 'shell-open')}>
      <aside className="sidebar" aria-label="Main navigation">
        <Link to="/" className="brand">
          <img className="brand-logo" src={APP_LOGO} alt="" />
          <span className="brand-name">{APP_NAME}</span>
        </Link>
        <nav className="nav">
          {groups(items).map(([section, entries]) => (
            <div key={section || 'main'} className="nav-group">
              {section ? <p className="nav-section">{section}</p> : null}
              {entries.map(({ path, label, icon: Icon }) => (
                <NavLink key={path} to={path} end={path === '/'} className={({ isActive }) => clsx('nav-link', isActive && 'nav-link-active')}>
                  {Icon ? <Icon size={18} aria-hidden /> : null}
                  <span>{label}</span>
                </NavLink>
              ))}
            </div>
          ))}
        </nav>
      </aside>
      {open ? <button type="button" className="scrim" aria-label="Close the menu" onClick={() => setOpen(false)} /> : null}
      <div className="main">
        <header className="topbar">
          <button type="button" className="icon-button menu-button" aria-label="Open the menu" onClick={() => setOpen(true)}>
            <Menu size={20} />
          </button>
          <div className="topbar-spacer" />
          <button
            type="button"
            className="icon-button"
            onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
            aria-label={theme === 'dark' ? 'Use the light theme' : 'Use the dark theme'}
          >
            {theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
          </button>
          {user ? (
            <div className="user-menu">
              <button type="button" className="user-button" aria-expanded={menu} aria-haspopup="menu" onClick={() => setMenu(!menu)}>
                <Avatar name={user.full_name} size={30} />
                <span className="user-name">{user.full_name}</span>
              </button>
              {menu ? (
                <div className="menu" role="menu">
                  <div className="menu-head">
                    <strong>{user.full_name}</strong>
                    <span>{user.email}</span>
                    <Badge tone="info">{roleLabel(user.role)}</Badge>
                  </div>
                  <Link to="/profile" className="menu-item" role="menuitem">
                    <UserRound size={16} aria-hidden /> Profile
                  </Link>
                  <button type="button" className="menu-item" role="menuitem" onClick={logout}>
                    <LogOut size={16} aria-hidden /> Sign out
                  </button>
                </div>
              ) : null}
            </div>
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
