/**
 * The sign-in pages' design (src/auth/brand.ts, written by the platform from the brand and the
 * product's brief). The layout follows the UI style:
 *
 *   'minimal'   brand top left, the form high in a narrow column, line art across a hairline
 *   'bento'     tiles: a tall form tile, the headline on a brand tile, art, points, a preview
 *   'collage'   a floating form card beside a layered collage of the app's own screens
 *   'centered'  one card in the upper middle over a full-bleed backdrop, art and points beside
 *   'split'     a brand panel with a large illustration and the points; the form on the right
 *   'editorial' an oversized headline, numbered points and a figure; the form in a ruled column
 *   'poster'    a colour block with the name in display type and sticker points; the form beside
 */
export type AuthLayoutKind = 'minimal' | 'bento' | 'collage' | 'centered' | 'split' | 'editorial' | 'poster';

/** The illustration's subject, from the product's domain (src/auth/illustrations.tsx). */
export type Motif =
  | 'finance'
  | 'calendar'
  | 'health'
  | 'cafe'
  | 'events'
  | 'books'
  | 'learning'
  | 'commerce'
  | 'logistics'
  | 'fitness'
  | 'travel'
  | 'property'
  | 'people'
  | 'tasks'
  | 'generic';

export interface ValuePoint {
  title: string;
  detail?: string;
}

export interface AuthBrand {
  layout: AuthLayoutKind;
  motif: Motif;
  /** What the product does, beside the form (empty: APP_HIGHLIGHTS). */
  points: ValuePoint[];
  /** The product's module names, for the preview of the app (empty: the points' titles). */
  modules: string[];
}

/** Everything a sign-in page shows besides its form. */
export interface AuthDesign {
  layout: AuthLayoutKind;
  motif: Motif;
  headline: string;
  points: ValuePoint[];
  modules: string[];
}
