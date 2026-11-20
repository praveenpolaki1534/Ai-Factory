import clsx from 'clsx';
import type { LucideIcon } from 'lucide-react';
import type { ReactNode } from 'react';
import { Link, NavLink } from 'react-router-dom';

/** The sidebar's frame: the brand on top, the navigation, an optional footer at the bottom. */
export function Sidebar({ brand, footer, children }: { brand?: ReactNode; footer?: ReactNode; children: ReactNode }) {
  return (
    <aside className="sidebar" aria-label="Main navigation">
      {brand}
      <nav className="nav">{children}</nav>
      {footer ? <div className="sidebar-foot">{footer}</div> : null}
    </aside>
  );
}

/** The product's logo and name, linking home. */
export function Brand({ name, logo, to = '/' }: { name: string; logo: string; to?: string }) {
  return (
    <Link to={to} className="brand">
      <img className="brand-logo" src={logo} alt="" />
      <span className="brand-name">{name}</span>
    </Link>
  );
}

/** Entries under an optional section heading ("Administration"). */
export function NavGroup({ label, children }: { label?: string; children: ReactNode }) {
  return (
    <div className="nav-group">
      {label ? <p className="nav-section">{label}</p> : null}
      {children}
    </div>
  );
}

/** One sidebar entry: an icon and a label; highlighted on its page (and pages under it). */
export function NavItem({ to, label, icon: Icon, end, count }: { to: string; label: string; icon?: LucideIcon; end?: boolean; count?: number }) {
  return (
    <NavLink to={to} end={end ?? to === '/'} className={({ isActive }) => clsx('nav-link', isActive && 'nav-link-active')}>
      {Icon ? <Icon size={18} aria-hidden /> : null}
      <span>{label}</span>
      {count !== undefined ? <span className="nav-count">{count}</span> : null}
    </NavLink>
  );
}
