import { cva, type VariantProps } from "class-variance-authority";

/**
 * One height scale for every control (see `field.tsx`): 36px (`default`) and 32px (`sm`) with a
 * mouse; 40px on phones and touch screens, where a smaller target is hard to hit.
 */
export const CONTROL_HEIGHT = "h-9 max-sm:h-10 pointer-coarse:h-10";
export const CONTROL_HEIGHT_SM = "h-8 max-sm:h-10 pointer-coarse:h-10";

export const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-md text-sm font-medium transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:pointer-events-none disabled:opacity-50",
  {
    variants: {
      variant: {
        default: "bg-primary text-primary-foreground hover:bg-primary/90",
        outline: "border border-border bg-background hover:bg-muted",
        ghost: "hover:bg-muted",
      },
      size: {
        default: `${CONTROL_HEIGHT} px-4 py-2`,
        sm: `${CONTROL_HEIGHT_SM} px-3`,
        icon: `${CONTROL_HEIGHT} aspect-square px-0`,
      },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);

export type ButtonVariantProps = VariantProps<typeof buttonVariants>;
