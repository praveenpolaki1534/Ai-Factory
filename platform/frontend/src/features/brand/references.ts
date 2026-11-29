import type { Brand, DesignReference } from "@/features/brand/queries";

/** The project's design references; an API from before them serves none. */
export function designReferences(brand: Brand | undefined): readonly DesignReference[] {
  return brand && Array.isArray(brand.references) ? brand.references : [];
}
