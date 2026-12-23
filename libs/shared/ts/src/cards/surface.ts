import { tv, type VariantProps } from "tailwind-variants";

/**
 * A card's fill by where it sits: "raised" on the page or a panel, "inset" inside
 * a card.
 */
export const surfaceVariants = tv({
  variants: {
    tone: { raised: "bg-card", inset: "bg-inset" },
  },
  defaultVariants: { tone: "raised" },
});

export type SurfaceTone = NonNullable<
  VariantProps<typeof surfaceVariants>["tone"]
>;

/** The tone of a surface set on one of this tone: one step off it, so it reads as its own sheet. */
export const NESTED_TONE: Record<SurfaceTone, SurfaceTone> = {
  raised: "inset",
  inset: "raised",
};
