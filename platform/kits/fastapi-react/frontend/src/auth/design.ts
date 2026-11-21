import { APP_HIGHLIGHTS, APP_NAME, APP_TAGLINE } from '@/app/config';

import { AUTH_BRAND } from './brand';
import type { AuthBrand, AuthDesign } from './types';

/**
 * The sign-in page's content: the platform's design (brand.ts) with the app's own words. Empty
 * points fall back to the highlights in config.ts, an empty preview to the points' titles; a
 * tagline that only repeats the name says what the app is for instead.
 */
export function authDesign(brand: AuthBrand = AUTH_BRAND): AuthDesign {
  const points = brand.points.length > 0 ? brand.points : APP_HIGHLIGHTS.map((title) => ({ title }));
  const modules = brand.modules.length > 0 ? brand.modules : points.map((point) => point.title);
  const tagline: string = APP_TAGLINE;
  const headline = tagline && tagline !== APP_NAME ? tagline : `Everything ${APP_NAME} does, in one place.`;
  return { layout: brand.layout, motif: brand.motif, headline, points: points.slice(0, 3), modules: modules.slice(0, 6) };
}
