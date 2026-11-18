import type { LucideIcon } from 'lucide-react';
import { type ComponentType, lazy, type LazyExoticComponent, type ReactNode } from 'react';

/** A screen of a feature: an absolute path ("/courses", "/courses/:id") and what it shows. */
export interface FeatureRoute {
  path: string;
  element: ReactNode;
  /** Only these roles may open it (the others see "no access"); every signed-in user if left out. */
  roles?: readonly string[];
}

/** An entry of the sidebar. */
export interface FeatureNavItem {
  label: string;
  path: string;
  icon?: LucideIcon;
  roles?: readonly string[];
  /** Lower comes first; the dashboard is 0, administration 80 and above. */
  order?: number;
  /** A heading the entry is grouped under ("Administration"). */
  section?: string;
}

export interface Feature {
  key: string;
  routes: FeatureRoute[];
  nav?: FeatureNavItem[];
}

/**
 * Declares a feature. `src/features/<name>/index.tsx` default-exports one and the app picks it
 * up by itself: its routes and its sidebar entries need no change anywhere else.
 */
export function defineFeature(feature: Feature): Feature {
  return feature;
}

/**
 * A page whose code is downloaded when it is first opened, so the first screen loads only its
 * own code (and heavy libraries such as charts or editors only where they are used):
 *
 *   const CoursesPage = lazyPage(() => import('./CoursesPage'), 'CoursesPage');
 *   defineFeature({ key: 'courses', routes: [{ path: '/courses', element: <CoursesPage /> }] });
 */
export function lazyPage<M extends object, K extends keyof M>(
  load: () => Promise<M>,
  name: K,
): LazyExoticComponent<ComponentType> {
  return lazy(async () => ({ default: (await load())[name] as unknown as ComponentType }));
}
