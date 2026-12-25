import { tv } from "tailwind-variants";

/**
 * The one background dimension for a HeroUI part that has no variant for it (a track, a
 * tab list, a card): the surface roles, at rest, on hover and on focus.
 */
export const fillVariants = tv({
  variants: {
    fill: {
      panel: "bg-panel",
      card: "bg-card",
      raised: "bg-raised",
      control: "bg-control",
      tint: "bg-tint",
      glass: "bg-glass",
    },
    hoverFill: { tint: "hover:bg-tint" },
    focusFill: { tint: "focus:bg-tint" },
  },
});

/** A thin line on a HeroUI part: around it, or under it as a rule. */
export const hairlineVariants = tv({
  variants: {
    side: { all: "border", bottom: "border-b" },
    tone: { default: "border-line", strong: "border-line-strong" },
  },
  defaultVariants: { side: "all", tone: "default" },
});

/**
 * isBordered is v2's bordered chip, a hairline on the variant's own fill (v3 documents
 * a border on secondary but ships none); hue secondary repaints an accent chip violet,
 * a colour v3 dropped, and streak orange.
 */
export const chipVariants = tv({
  variants: {
    isBordered: { true: "gaia-chip-bordered", false: "" },
    /** Keeps a chip readable on a GlowBackdrop in light. */
    isOnGlow: { true: "gaia-chip-on-glow", false: "" },
    hue: {
      default: "",
      secondary: "gaia-hue-secondary",
      streak: "bg-tag-orange-soft [&>.chip__label]:text-tag-orange",
    },
    // DESIGN.md's status pairs: a soft tint behind the word in its colour
    status: {
      none: "",
      default: "bg-control text-ink-muted",
      danger: "bg-danger-soft text-danger",
      success: "bg-success-soft text-success",
      warning: "bg-warning-soft text-warning",
      info: "bg-tag-blue-soft text-tag-blue",
    },
    // compact: a row's fact chip, an icon and a few words 6px in with a 4px gap
    inset: { default: "", compact: "gap-1 px-1.5" },
  },
  defaultVariants: {
    isBordered: false,
    isOnGlow: false,
    hue: "default",
    status: "none",
    inset: "default",
  },
});

/**
 * The round to-do checkbox on Checkbox.Control: a 2px ring in its priority's
 * colour that fills solid when ticked, a check in the page colour on it.
 * fill muted is the quieter tick of a subtask; size sm is its 16px box.
 */
export const checkboxVariants = tv({
  base: "rounded-full border-2 bg-transparent shadow-none before:rounded-full",
  variants: {
    ring: {
      none: "border-control-hover",
      low: "border-tag-blue",
      medium: "border-tag-yellow",
      high: "border-tag-red",
    },
    fill: {
      default:
        "before:bg-foreground in-data-[selected=true]:border-foreground [&_svg]:text-background",
      muted:
        "before:bg-muted in-data-[selected=true]:border-muted [&_svg]:text-background",
    },
    size: {
      sm: "size-4 [&_svg]:h-2 [&_svg]:w-3",
      md: "size-5 [&_svg]:h-3 [&_svg]:w-4",
    },
  },
  defaultVariants: { ring: "none", fill: "default", size: "md" },
});

/**
 * v2's small switch on v3's Switch parts: a 40x24 round track (control off, accent
 * on) with a 16px white thumb 4px in, where v3 draws a squarer track and a dark pill.
 */
export const switchVariants = tv({
  slots: {
    control:
      "rounded-full [--switch-control-bg-checked-hover:var(--accent)] [--switch-control-bg-checked:var(--accent)] [--switch-control-bg-hover:var(--color-control)] [--switch-control-bg-pressed:var(--color-control)] [--switch-control-bg:var(--color-control)]",
    thumb:
      "rounded-full bg-on-dark shadow-none in-data-[selected=true]:bg-on-dark",
  },
  variants: {
    /** sm sits inside a 36px property row beside 18px app logos and 14px text. */
    size: {
      md: {
        control: "h-6 w-10",
        thumb: "ms-1 size-4 [--switch-thumb-offset:1rem]",
      },
      sm: {
        control: "h-5 w-8",
        thumb: "ms-0.5 size-4 [--switch-thumb-offset:0.75rem]",
      },
    },
  },
  defaultVariants: { size: "md" },
});

/** v2's Avatar isBordered: a 2px line-strong ring outside a 2px background gap; gaia-avatar-bordered in base.css. tile is a rounded-square inset app logo (connected apps). */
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
    /** bare, on Backdrop, Container and Dialog alike: a dialog that is its own surface and animates itself (a letter): no body, chrome or built-in motion. glass blurs the page behind it; sunken is a backdrop for a picture. */
    surface: {
      bare: "gaia-modal-bare",
      glass: "border-0 bg-glass outline-0 backdrop-blur-3xl",
      inset: "bg-inset",
      sunken: "bg-sunken",
    },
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
 * the fill; underlined is v2's focus underline; translucent and subtle are card
 * at 50% and 30% (lifting on hover). placeholder takes the tone scale (tone.ts).
 */
export const inputVariants = tv({
  variants: {
    size: { sm: "gaia-input-sm", md: "" },
    variant: {
      default: "",
      bare: "gaia-input-bare",
      // text edited in place: bare, and no minimum height, so the line never moves on focus
      inline: "gaia-input-inline",
      // a control inside an editor's card: inset, 12px corners, 36px, no ring
      sunken: "gaia-input-sunken",
      // a block of writing on a card: 16px corners, 14px inset, no ring
      filled: "gaia-input-filled",
      /** The chat message box: bare, with room round the words. */
      composer: "gaia-input-bare px-3 py-2 shadow-none focus:ring-0",
      transparent: "gaia-input-transparent",
      underlined: "gaia-input-underlined",
      translucent: "gaia-input-translucent",
      subtle: "gaia-input-subtle",
    },
    /** pill: a line to GAIA under a phone's cards, round and tall enough for a thumb. */
    shape: { default: "", pill: "gaia-input-pill" },
    placeholder: {
      default: "",
      body: "placeholder:text-ink-body",
      muted: "placeholder:text-ink-muted",
      faint: "placeholder:text-ink-faint",
      ghost: "placeholder:text-ink-ghost",
    },
  },
  defaultVariants: {
    size: "md",
    variant: "default",
    shape: "default",
    placeholder: "default",
  },
});

/** A Table root's surface: card is v2's default wrapper (16px padded inset card), plain v2's removeWrapper; gaia.css. */
export const tableVariants = tv({
  variants: {
    surface: {
      card: "gaia-table-card",
      flush: "gaia-table-flush bg-card",
      plain: "gaia-table-plain",
    },
    /** Pins the first column while the rest scroll sideways, on the page background. */
    stickyFirstColumn: { true: "gaia-table-sticky-first" },
  },
  defaultVariants: { surface: "card" },
});

/**
 * surface raised: v2's quieter divider on a card; gaia-separator-raised in gaia.css.
 * surface page: an opaque hairline under a page heading.
 */
export const separatorVariants = tv({
  variants: {
    surface: {
      default: "",
      raised: "gaia-separator-raised",
      page: "rounded-none bg-line",
    },
  },
  defaultVariants: { surface: "default" },
});

/** The surface a Skeleton sits on: raised shows it as control inside a card, where HeroUI's own fill disappears; gaia.css. */
export const skeletonVariants = tv({
  variants: {
    surface: { default: "", raised: "gaia-skeleton-raised" },
  },
  defaultVariants: { surface: "default" },
});

/**
 * An overlay's surface on Popover.Content, Tooltip.Content, Select.Popover or
 * Dropdown.Popover. Every one is the sheet colour; accent, foreground and danger are v2's coloured
 * tooltips (color="primary" | "foreground" | "danger"), arrow included.
 * backdrop opaque dims the page behind it (v2's backdrop="opaque").
 */
export const overlayVariants = tv({
  variants: {
    surface: {
      default: "",
      accent: "gaia-overlay-accent",
      foreground: "gaia-overlay-foreground",
      danger: "gaia-overlay-danger",
      bare: "gaia-overlay-bare",
    },
    backdrop: { none: "", opaque: "gaia-overlay-opaque" },
    /** none: content that runs to the edge, such as a link's picture. */
    inset: { default: "", none: "p-0" },
  },
  defaultVariants: { surface: "default", backdrop: "none", inset: "default" },
});

/** A radio laid out as a selectable row, filled when picked. */
export const radioVariants = tv({
  variants: { look: { default: "", row: "rounded-xl p-2.5" } },
  defaultVariants: { look: "default" },
});
