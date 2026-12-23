import { tv } from "tailwind-variants";

/** The plain button Radix triggers and native forms need; everything else takes GaiaButton. */
export const buttonVariants = tv({
  base: "inline-flex shrink-0 cursor-pointer items-center justify-center gap-2 whitespace-nowrap rounded-md text-sm font-medium outline-none transition-all duration-300 focus-visible:ring-3 focus-visible:ring-ring/50 active:scale-95 disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  variants: {
    variant: {
      default: "bg-accent text-accent-foreground hover:bg-accent-hover",
      control: "bg-control text-ink-muted hover:bg-control-hover",
      selected: "bg-accent-soft text-accent hover:bg-accent-soft-hover",
      card: "bg-card text-ink hover:bg-card-hover",
      ghost: "",
      quiet: "text-ink-muted hover:bg-control-hover hover:text-ink",
      "quiet-danger": "text-ink-faint hover:bg-control-hover hover:text-danger",
      header: "hover:bg-accent-soft hover:text-accent",
      media:
        "on-media bg-black/60 text-white hover:bg-black/40 light:bg-black light:hover:bg-black/80",
    },
    size: {
      default: "h-9 rounded-xl px-4 py-2 has-[>svg]:px-3",
      round: "size-9 rounded-full",
      square: "size-9 rounded-lg",
      icon: "size-9 rounded-xl p-1",
      mini: "size-7",
    },
  },
  defaultVariants: {
    variant: "default",
    size: "default",
  },
});
