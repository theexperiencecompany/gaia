import type { ReactNode } from "react";
import { tv, type VariantProps } from "tailwind-variants";

/** quiet sits on a card or panel; accent marks the thing the page wants tried. */
const iconTileVariants = tv({
  base: "flex shrink-0 items-center justify-center",
  variants: {
    tone: { accent: "bg-accent-soft text-accent", quiet: "bg-chip" },
    size: {
      sm: "size-9 rounded-xl",
      md: "size-12 rounded-xl",
      lg: "size-16 rounded-2xl",
    },
  },
  defaultVariants: { tone: "quiet", size: "sm" },
});

interface IconTileProps extends VariantProps<typeof iconTileVariants> {
  readonly children: ReactNode;
  readonly className?: string;
}

/** An icon on its own small square, in the icon's colour. */
export function IconTile({ tone, size, className, children }: IconTileProps) {
  return (
    <span className={iconTileVariants({ tone, size, className })}>
      {children}
    </span>
  );
}
