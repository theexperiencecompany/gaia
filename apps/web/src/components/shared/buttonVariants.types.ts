import type { VariantProps } from "tailwind-variants";

import type {
  BUTTON_ELEVATION_CLASSES,
  BUTTON_HOVER_TONE_CLASSES,
  BUTTON_INSET_CLASSES,
  buttonVariants,
} from "./buttonVariants";

export type ButtonHoverTone = keyof typeof BUTTON_HOVER_TONE_CLASSES;

export type ButtonInset = keyof typeof BUTTON_INSET_CLASSES;

export type ButtonElevation = keyof typeof BUTTON_ELEVATION_CLASSES;

type AnyButtonVariants = VariantProps<typeof buttonVariants>;

/**
 * The looks a button may have, closed: primary is the raised main one, default-soft every
 * other. HeroUI's own greys and its outline are left out, so nothing can be nearly the same.
 */
export type GaiaButtonVariant = Exclude<
  NonNullable<AnyButtonVariants["variant"]>,
  "secondary" | "tertiary" | "outline"
>;

export type ButtonVariants = Omit<AnyButtonVariants, "variant"> & {
  variant?: GaiaButtonVariant;
};
