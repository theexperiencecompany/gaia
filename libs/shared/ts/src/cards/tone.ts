import { tv } from "tailwind-variants";

/**
 * The one text-colour dimension for HeroUI content and controls: the ink roles, loudest
 * to quietest, and the accent. Buttons pair it with hoverTone (buttonVariants.ts), fields
 * with placeholder (controlVariants.ts).
 */
export const TEXT_TONE_CLASSES = {
  default: "",
  strong: "text-ink-strong",
  ink: "text-ink",
  body: "text-ink-body",
  muted: "text-ink-muted",
  faint: "text-ink-faint",
  ghost: "text-ink-ghost",
  accent: "text-accent",
  success: "text-success",
  warning: "text-warning",
  danger: "text-danger",
} as const;

export type TextTone = keyof typeof TEXT_TONE_CLASSES;

/**
 * interactive: the quiet text brightens on hover (v2's muted menu items). selectedTone is
 * a tab's colour while selected; brand names a company's own colour; isPicked reads the
 * user-chosen colour in --picked.
 */
export const toneVariants = tv({
  variants: {
    tone: TEXT_TONE_CLASSES,
    interactive: { true: "transition hover:text-ink-strong", false: "" },
    selectedTone: {
      ink: "data-[selected=true]:text-ink",
      strong: "data-[selected=true]:text-ink-strong",
      "on-accent": "data-[selected=true]:text-accent-foreground",
    },
    brand: {
      x: "text-x-blue",
      discord: "text-discord",
      whatsapp: "text-whatsapp",
    },
    isPicked: { true: "text-picked", false: "" },
  },
  defaultVariants: { tone: "default", interactive: false },
});
