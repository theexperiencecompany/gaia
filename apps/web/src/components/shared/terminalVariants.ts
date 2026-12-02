import { tv } from "tailwind-variants";

/** A terminal pane: black, monospace, wrapping long lines. */
export const terminalVariants = tv({
  base: "max-h-[60vh] overflow-auto rounded-2xl bg-black p-3 font-mono text-xs leading-relaxed",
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
