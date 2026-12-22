import { tv } from "tailwind-variants";

/** light is v2's 15% status tint on a soft Chip or Button (the soft tokens default to v2's 20%); gaia-tint-light in gaia.css. */
export const SOFT_TINT_CLASSES = {
  default: "",
  light: "gaia-tint-light",
} as const;

/**
 * A selected chip lifts on a shadow tinted by its own fill (v2's Chip variant="shadow");
 * isBordered is v2's bordered chip, a hairline on the variant's own fill (v3 documents
 * a border on secondary but ships none); hue secondary repaints an accent chip as v2's
 * purple secondary, a colour v3 dropped, and hue brand gives it v2's text-primary label
 * (#00bbff, not the soft #66aaf9). isOnGlow keeps a chip readable on a GlowBackdrop in light.
 */
export const chipVariants = tv({
  variants: {
    isSelected: { true: "gaia-chip-selected", false: "" },
    isBordered: { true: "gaia-chip-bordered", false: "" },
    isOnGlow: { true: "gaia-chip-on-glow", false: "" },
    tint: SOFT_TINT_CLASSES,
    hue: {
      default: "",
      secondary: "gaia-hue-secondary",
      brand: "gaia-hue-brand",
    },
  },
  defaultVariants: {
    isSelected: false,
    isBordered: false,
    isOnGlow: false,
    tint: "default",
    hue: "default",
  },
});

/** v2's Avatar isBordered: a 2px zinc-700 ring outside a 2px background gap; gaia-avatar-bordered in base.css. tile is a rounded-square zinc-900 app logo (connected apps). */
export const avatarVariants = tv({
  variants: {
    isBordered: { true: "gaia-avatar-bordered", false: "" },
    look: { round: "", tile: "gaia-avatar-tile" },
  },
  defaultVariants: { isBordered: false, look: "round" },
});

/** v2's wide modal sizes, which v3 lacks (it stops at lg, 32rem), on Modal.Dialog, whose Container then takes no size; inset none drops v3's 24px dialog padding for a dialog that lays out its own. */
export const modalVariants = tv({
  variants: {
    inset: { none: "p-0" },
    /** bare, on Backdrop, Container and Dialog alike: a dialog that is its own surface and animates itself (a letter): no body, chrome or built-in motion. */
    surface: { bare: "gaia-modal-bare" },
    size: {
      xl: "gaia-modal-xl",
      "2xl": "gaia-modal-2xl",
      "3xl": "gaia-modal-3xl",
      "4xl": "gaia-modal-4xl",
      "5xl": "gaia-modal-5xl",
    },
  },
});

/** v2's small slider (4px track, 20px thumb); md is the gaia-layer default. indigo paints fill and thumbs indigo (quiet hours). */
export const sliderVariants = tv({
  variants: {
    size: { sm: "gaia-slider-sm", md: "" },
    color: { accent: "", indigo: "gaia-slider-indigo" },
  },
  defaultVariants: { size: "md", color: "accent" },
});

/**
 * A text field's size (sm is v2's 32px field on a TextField root or Input), its
 * fill and its placeholder colour. variant goes on the Input, TextArea, InputGroup
 * or Select.Trigger itself: bare drops fill, inset and ring; transparent drops only
 * the fill; underlined is v2's focus underline; translucent and subtle are zinc-800
 * at 50% and 30% (lifting on hover). placeholder takes the tone scale (tone.ts).
 */
export const inputVariants = tv({
  variants: {
    size: { sm: "gaia-input-sm", md: "" },
    variant: {
      default: "",
      bare: "gaia-input-bare",
      transparent: "gaia-input-transparent",
      underlined: "gaia-input-underlined",
      translucent: "gaia-input-translucent",
      subtle: "gaia-input-subtle",
    },
    placeholder: {
      default: "",
      dim: "placeholder:text-zinc-300",
      muted: "placeholder:text-zinc-400",
      faint: "placeholder:text-zinc-500",
      subtle: "placeholder:text-zinc-600",
      ghost: "placeholder:text-zinc-700",
    },
  },
  defaultVariants: { size: "md", variant: "default", placeholder: "default" },
});

/** A Table root's surface: card is v2's default wrapper (16px padded zinc-900 card), plain v2's removeWrapper; gaia.css. */
export const tableVariants = tv({
  variants: {
    surface: { card: "gaia-table-card", plain: "gaia-table-plain" },
    /** Pins the first column while the rest scroll sideways, on the page background. */
    stickyFirstColumn: { true: "gaia-table-sticky-first" },
  },
  defaultVariants: { surface: "card" },
});

/** surface raised: v2's quieter divider on a raised (zinc-800) surface, zinc-700 at 50%; gaia-separator-raised in gaia.css. */
export const separatorVariants = tv({
  variants: { surface: { default: "", raised: "gaia-separator-raised" } },
  defaultVariants: { surface: "default" },
});

/**
 * An overlay's surface on Popover.Content, Tooltip.Content, Select.Popover or
 * Dropdown.Popover: raised is v2's zinc-800 off a zinc-900 page, secondary the
 * #1a1a1a sidebar surface; accent, foreground and danger are v2's coloured
 * tooltips (color="primary" | "foreground" | "danger"), arrow included.
 * backdrop opaque dims the page behind it (v2's backdrop="opaque").
 */
export const overlayVariants = tv({
  variants: {
    surface: {
      default: "",
      raised: "gaia-overlay-raised",
      secondary: "gaia-overlay-secondary",
      accent: "gaia-overlay-accent",
      foreground: "gaia-overlay-foreground",
      danger: "gaia-overlay-danger",
      bare: "gaia-overlay-bare",
    },
    backdrop: { none: "", opaque: "gaia-overlay-opaque" },
  },
  defaultVariants: { surface: "default", backdrop: "none" },
});

/** v2's checkbox sizes (v3 has one, 16px), and an unchecked control drawn as a dashed ring in a status colour (v2's todo circle); gaia.css. */
export const checkboxVariants = tv({
  variants: {
    size: {
      sm: "",
      md: "gaia-checkbox-md",
      lg: "gaia-checkbox-lg",
    },
    ring: {
      none: "",
      danger: "gaia-checkbox-ring gaia-checkbox-ring-danger",
      warning: "gaia-checkbox-ring gaia-checkbox-ring-warning",
      accent: "gaia-checkbox-ring gaia-checkbox-ring-accent",
      muted: "gaia-checkbox-ring gaia-checkbox-ring-muted",
    },
  },
  defaultVariants: { size: "sm", ring: "none" },
});
