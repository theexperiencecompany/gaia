import { buttonVariants as heroButtonVariants } from "@heroui/styles";
import { TEXT_TONE_CLASSES } from "@shared/cards/tone";
import { tv } from "tailwind-variants";

/** The colour a quiet button's text takes on hover; v2 set it per button, so "none" keeps the tone. */
export const BUTTON_HOVER_TONE_CLASSES = {
  none: "",
  foreground: "hover:text-foreground",
  strong: "hover:text-ink-strong",
  ink: "hover:text-ink",
  body: "hover:text-ink-body",
  muted: "hover:text-ink-muted",
  accent: "hover:text-accent",
} as const;

/** Horizontal inset: tight is v2's px-2 compact button, snug 12px, hug a text action on a 4px label inset, none is flush. */
export const BUTTON_INSET_CLASSES = {
  default: "",
  slim: "p-1",
  tight: "px-2",
  hug: "px-1",
  snug: "px-3",
  none: "p-0",
} as const;

/** Floating: a control pinned over a raised sheet (a letter's close and open controls), lifted off it. */
export const BUTTON_ELEVATION_CLASSES = {
  none: "",
  floating: "shadow-object",
} as const;

/** A picked swatch or tile, ringed in the text colour. */
const BUTTON_SELECTED_CLASSES = {
  true: "outline-2 outline-ink outline-offset-2",
  false: "",
} as const;

const GAIA_DIMENSIONS = {
  isSelected: BUTTON_SELECTED_CLASSES,
  tone: TEXT_TONE_CLASSES,
  hoverTone: BUTTON_HOVER_TONE_CLASSES,
  inset: BUTTON_INSET_CLASSES,
  elevation: BUTTON_ELEVATION_CLASSES,
};

const GAIA_DEFAULTS = {
  isSelected: false,
  tone: "default",
  hoverTone: "none",
  inset: "default",
  elevation: "none",
} as const;

/** Tone, hover tone and inset: the GAIA dimensions layered on any HeroUI button variant. Every button has the same round ends (gaia.css), so shape is not one of them. */
export const buttonOverlayVariants = tv({
  variants: GAIA_DIMENSIONS,
  defaultVariants: GAIA_DEFAULTS,
});

/**
 * The looks HeroUI's Button lacks. HeroUI's primary is the raised main button, one to a
 * screen or card; default-soft is every other button. success-soft and warning-soft
 * carry a meaning (danger flat is HeroUI's danger-soft), text
 * (the small inline text action, 4px by 8px, no fill) and scrim (a control over a picture).
 */
const GAIA_BUTTON_FILLS = {
  // v2's flat hover kept the fill and dimmed the whole button to 90%
  "default-soft":
    "bg-default-soft text-default-soft-foreground hover:opacity-90 active:opacity-90",
  "success-soft":
    "bg-success-soft text-success hover:opacity-90 active:opacity-90",
  "warning-soft":
    "bg-warning-soft text-warning hover:opacity-90 active:opacity-90",
  // GAIA's quiet fills, each lifting on the row hover
  panel: "bg-panel text-ink-muted hover:bg-tint",
  inset: "bg-inset text-ink-muted hover:bg-tint",
  glass: "bg-glass text-ink backdrop-blur-md hover:bg-tint",
  // rows of the app's sidebar: a menu, not buttons, so they keep soft corners (gaia.css).
  // nav-accent is the one that starts something new, or the settings page that is open.
  nav: "gaia-nav-row bg-transparent text-ink-muted hover:bg-default-soft hover:text-ink-body",
  "nav-active": "gaia-nav-row bg-default-soft text-ink-body",
  "nav-accent":
    "gaia-nav-row bg-accent-soft text-accent hover:opacity-90 active:opacity-90",
  /** The colour in --picked, solid or as a tint. */
  picked: "bg-picked",
  "picked-soft": "bg-picked-soft text-picked",
  text: "h-auto min-h-0 min-w-0 bg-transparent px-2 py-1 hover:bg-transparent active:bg-transparent",
  // a control laid over a picture: a frosted dark disc that reads on any image
  scrim:
    "on-media bg-scrim/50 text-on-dark backdrop-blur hover:bg-scrim/65 active:bg-scrim/65",
  // v2's light hover was its flat default fill, zinc-700 at 40%
  quiet: "bg-transparent hover:bg-default-soft active:bg-default-soft",
  // lifted under the pointer and while its editor is open; it holds still on press, as the field it stands for
  property:
    "bg-transparent hover:bg-tint active:bg-tint aria-expanded:bg-tint active:transform-none data-[pressed=true]:bg-tint data-[pressed=true]:transform-none",
  // a control set into an editor's card, and one with no fill there
  sunken: "bg-inset hover:bg-control active:bg-control",
  "raised-ghost": "bg-transparent hover:bg-control active:bg-control",
  // a gallery card's whole-surface press target, as the marketplace's integration cards: lighter under the pointer, never shrinking
  card: "bg-card hover:bg-card-hover active:bg-card-hover active:transform-none data-[pressed=true]:transform-none",
  // a list row's full-row press target; aria-current marks the row open in the sidebar
  row: "bg-transparent hover:bg-tint active:bg-tint active:transform-none aria-[current=true]:bg-tint data-[pressed=true]:transform-none",
} as const;

type GaiaButtonFill = keyof typeof GAIA_BUTTON_FILLS;

export function isGaiaButtonFill(variant: string): variant is GaiaButtonFill {
  return Object.hasOwn(GAIA_BUTTON_FILLS, variant);
}

/** HeroUI's button variants plus GAIA's fills and dimensions, extended the way HeroUI documents. */
export const buttonVariants = tv({
  extend: heroButtonVariants,
  variants: { variant: GAIA_BUTTON_FILLS, ...GAIA_DIMENSIONS },
  defaultVariants: GAIA_DEFAULTS,
});
