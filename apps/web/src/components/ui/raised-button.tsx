import type { ComponentPropsWithRef } from "react";
import { tv, type VariantProps } from "tailwind-variants";

const GLOSS =
  "border before:border-gleam/60 before:from-gleam/30 before:to-transparent hover:opacity-80";

const raisedButtonVariants = tv({
  base: "relative inline-flex cursor-pointer items-center justify-center gap-2 overflow-hidden whitespace-nowrap text-sm font-medium subpixel-antialiased shadow-raised transition-all duration-200 before:absolute before:inset-0 before:border-t before:bg-linear-to-b focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 active:scale-96 disabled:pointer-events-none disabled:opacity-50",
  variants: {
    /** black and white are flat on any theme; the rest carry the gloss. picked fills with the --picked colour. */
    tone: {
      accent: `${GLOSS} border-accent bg-accent text-on-bright`,
      warning: `${GLOSS} border-warning bg-warning text-on-bright`,
      picked: `${GLOSS} border-picked bg-picked text-on-dark`,
      neutral: `${GLOSS} border-control bg-control text-ink-strong before:border-gleam/20 before:from-gleam/10`,
      void: "border border-scrim bg-void text-on-dark before:border-transparent before:from-gleam/25 before:to-transparent hover:scale-98",
      sheet:
        "border border-transparent bg-sheet text-on-bright before:border-transparent before:from-transparent before:to-scrim/6 hover:scale-98",
    },
    shape: {
      default: "rounded-xl before:rounded-xl",
      large: "rounded-2xl before:rounded-2xl",
      pill: "rounded-full before:rounded-full",
    },
    size: {
      default: "h-10 px-4 py-2",
      sm: "h-9 px-4",
      lg: "h-11 px-8",
      icon: "h-10 w-10",
    },
  },
  defaultVariants: {
    tone: "accent",
    size: "default",
    shape: "default",
  },
});

export type RaisedButtonTone = NonNullable<
  VariantProps<typeof raisedButtonVariants>["tone"]
>;

export interface RaisedButtonProps
  extends ComponentPropsWithRef<"button">,
    VariantProps<typeof raisedButtonVariants> {}

export function RaisedButton({
  className,
  tone,
  size,
  shape,
  ...props
}: RaisedButtonProps) {
  return (
    <button
      className={raisedButtonVariants({ tone, size, shape, className })}
      {...props}
    />
  );
}
