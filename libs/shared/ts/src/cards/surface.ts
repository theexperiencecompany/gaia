import { tv, type VariantProps } from "tailwind-variants";

/**
 * The one shape of a card, for any element on web and mobile. card and panel sit on the page,
 * raised inside a panel, inset inside a card; input is the message box. sm is a row or a well inside a card, md a card,
 * lg a feature block. pad none keeps the corners and leaves the padding to the content.
 */
export const surfaceVariants = tv({
  variants: {
    tone: {
      card: "bg-card",
      panel: "bg-panel",
      raised: "bg-raised",
      inset: "bg-inset",
      input: "bg-input",
    },
    size: { sm: "rounded-xl", md: "rounded-2xl", lg: "rounded-3xl" },
    pad: { default: "", none: "" },
  },
  compoundVariants: [
    { size: "sm", pad: "default", class: "p-3" },
    { size: "md", pad: "default", class: "p-4" },
    { size: "lg", pad: "default", class: "p-6" },
  ],
  defaultVariants: { tone: "card", size: "md", pad: "default" },
});

export type SurfaceTone = NonNullable<
  VariantProps<typeof surfaceVariants>["tone"]
>;

/** The tone of a surface set on one of this tone: one step off it, so it reads as its own sheet. */
export const NESTED_TONE: Record<SurfaceTone, SurfaceTone> = {
  card: "inset",
  panel: "raised",
  raised: "inset",
  inset: "card",
  input: "card",
};
