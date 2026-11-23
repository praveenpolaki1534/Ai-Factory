import { ChevronRight, Search } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { ThemeSwitch } from "@/app/shell/TopBar";
import { Input } from "@/components/ui/field";
import { DangerZone } from "@/features/settings/DangerZone";
import { filterGroups, settingsGroups } from "@/features/settings/sections";
import { useSession } from "@/features/session/org-context";

export function SettingsPage() {
  const { me, org } = useSession();
  const [query, setQuery] = useState("");
  const groups = filterGroups(settingsGroups(me.user.is_platform_admin), query);
  return (
    <div className="max-w-3xl space-y-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold md:text-[1.75rem]">Settings</h1>
          <p className="text-sm text-muted-foreground">
            {org ? (
              <>
                {org.name}, where you are {/^[aeiou]/.test(org.role) ? "an" : "a"} {org.role}.
              </>
            ) : (
              "Organization access, models and your own preferences."
            )}
          </p>
        </div>
        <div className="relative w-full sm:w-64">
          <Search
            aria-hidden="true"
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
          />
          <Input
            type="search"
            aria-label="Find a setting"
            placeholder="Find a setting"
            className="bg-card pl-9"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
            }}
          />
        </div>
      </div>

      {groups.length === 0 ? (
        <p className="rounded-lg border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
          No setting matches “{query.trim()}”. Try a single word, like “key” or “budget”.
        </p>
      ) : (
        groups.map((group) => (
          <section key={group.name} aria-labelledby={`settings-${group.name}`}>
            <h2 id={`settings-${group.name}`} className="mb-2 text-sm font-semibold">
              {group.name}
            </h2>
            <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
              {group.sections.map(({ to, title, detail, icon: Icon }) => (
                <li key={to}>
                  <Link
                    to={to}
                    className="group flex items-center gap-4 px-4 py-3.5 transition-colors hover:bg-muted/60 focus-visible:-outline-offset-2"
                  >
                    <span className="flex size-9 shrink-0 items-center justify-center rounded-md bg-accent-soft text-accent">
                      <Icon aria-hidden="true" className="size-[18px]" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block font-medium">{title}</span>
                      <span className="block text-sm text-muted-foreground">{detail}</span>
                    </span>
                    <ChevronRight
                      aria-hidden="true"
                      className="size-4 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5"
                    />
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        ))
      )}

      <section aria-labelledby="settings-appearance">
        <h2 id="settings-appearance" className="mb-2 text-sm font-semibold">
          Appearance
        </h2>
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-card px-4 py-3.5">
          <div>
            <p className="font-medium">Theme</p>
            <p className="text-sm text-muted-foreground">
              Light, dark, or whatever your device is set to. Saved in this browser.
            </p>
          </div>
          <div className="[&>div]:flex">
            <ThemeSwitch />
          </div>
        </div>
      </section>
      {org ? <DangerZone org={org} /> : null}
    </div>
  );
}
