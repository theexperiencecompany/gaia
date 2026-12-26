import { tv } from "tailwind-variants";

/** The plain element a Radix trigger needs (asChild); everything else takes GaiaButton, and heroui-usage fails anything that does not. */
export const buttonVariants = tv({
  base: "inline-flex shrink-0 cursor-pointer items-center justify-center gap-2 whitespace-nowrap rounded-full text-sm font-medium outline-none transition-all duration-300 focus-visible:ring-3 focus-visible:ring-ring/50 active:scale-95 disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  variants: {
    variant: {
      // GaiaButton's default-soft, muted: they stand side by side in the message box.
      control: "bg-default-soft text-ink-muted hover:opacity-90",
      ghost: "",
    },
    size: {
      round: "size-9",
      mini: "size-7",
    },
  },
  defaultVariants: {
    variant: "ghost",
    size: "round",
  },
});
