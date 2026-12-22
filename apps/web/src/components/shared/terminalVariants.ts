import { tv } from "tailwind-variants";

/** A terminal pane: black, monospace, wrapping long lines. */
export const terminalVariants = tv({
  base: "rounded-2xl bg-black p-3 font-mono text-xs leading-relaxed",
  variants: {
    /** full scrolls in a modal; preview shows the first lines inside a chat row. */
    size: {
      full: "max-h-[60vh] overflow-auto",
      preview: "max-h-48 overflow-hidden",
    },
  },
  defaultVariants: { size: "full" },
});

/** One terminal line by what it is: the command the user ran, what it printed, or what it printed as an error. */
export const terminalLineVariants = tv({
  base: "break-all whitespace-pre-wrap",
  variants: {
    kind: {
      command: "text-emerald-400",
      output: "text-zinc-300",
      error: "text-red-300/70",
    },
  },
  defaultVariants: { kind: "output" },
});
