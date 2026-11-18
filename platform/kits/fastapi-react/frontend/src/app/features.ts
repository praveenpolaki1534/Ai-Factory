import type { Feature, FeatureNavItem } from './feature';

// Every feature folder with an index.tsx registers itself here.
const modules = import.meta.glob<{ default: Feature }>('../features/*/index.tsx', { eager: true });

export const features: Feature[] = Object.values(modules)
  .map((module) => module.default)
  .filter((feature): feature is Feature => Boolean(feature?.key))
  .sort((a, b) => a.key.localeCompare(b.key));

function allowed(roles: readonly string[] | undefined, role: string | undefined): boolean {
  return !roles || (role !== undefined && roles.includes(role));
}

/** The sidebar entries a role sees, in order. */
export function navFor(role: string | undefined): FeatureNavItem[] {
  return features
    .flatMap((feature) => feature.nav ?? [])
    .filter((item) => allowed(item.roles, role))
    .sort((a, b) => (a.order ?? 50) - (b.order ?? 50) || a.label.localeCompare(b.label));
}

export { allowed as roleAllowed };
