import { ArrowLeft, SlidersHorizontal } from "lucide-react";
import { Link, NavLink, Outlet, useLocation } from "react-router";

import { useSession } from "@/features/session/org-context";
import { settingsGroups } from "@/features/settings/sections";
import { cn } from "@/lib/utils";

const item =
  "flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground";
const current = "bg-accent-soft font-medium text-foreground hover:bg-accent-soft";

/**
 * Frame for every /settings page: the settings stay listed beside the page from `lg` up, so
 * moving between them is one click. Narrower screens get a way back to the overview instead.
 */
export function SettingsLayout() {
  const { me } = useSession();
  const groups = settingsGroups(me.user.is_platform_admin);
  const overview = useLocation().pathname.replace(/\/$/, "") === "/settings";
  return (
    <div className="mx-auto flex w-full max-w-7xl gap-10">
      <nav aria-label="Settings" className="hidden w-56 shrink-0 lg:block">
        <div className="sticky top-0 space-y-5">
          <NavLink to="/settings" end className={({ isActive }) => cn(item, isActive && current)}>
            <SlidersHorizontal aria-hidden="true" className="size-4 shrink-0" />
            Overview
          </NavLink>
          {groups.map((group) => (
            <div key={group.name}>
              <p className="mb-1 px-2.5 text-xs font-semibold text-muted-foreground">
                {group.name}
              </p>
              <ul className="space-y-0.5">
                {group.sections.map(({ to, title, icon: Icon }) => (
                  <li key={to}>
                    <NavLink to={to} className={({ isActive }) => cn(item, isActive && current)}>
                      <Icon aria-hidden="true" className="size-4 shrink-0" />
                      {title}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </nav>
      <div className="min-w-0 flex-1">
        {overview ? null : (
          <Link
            to="/settings"
            className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground lg:hidden"
          >
            <ArrowLeft aria-hidden="true" className="size-4" />
            All settings
          </Link>
        )}
        <Outlet />
      </div>
    </div>
  );
}
