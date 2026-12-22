import { cva, type VariantProps } from "class-variance-authority";
import type * as React from "react";
import { Text as RNText } from "react-native";
import { cn } from "@/lib/utils";

const textVariants = cva("text-foreground text-base", {
  variants: {
    variant: {
      default: "",
      h1: "text-4xl font-extrabold tracking-tight text-center",
      h2: "text-3xl font-semibold tracking-tight",
      h3: "text-2xl font-semibold tracking-tight",
      h4: "text-xl font-semibold tracking-tight",
      p: "leading-7",
      blockquote: "border-l-2 border-border pl-4 italic",
      code: "bg-default rounded px-1 py-0.5 font-mono text-sm",
      lead: "text-xl text-muted",
      large: "text-lg font-semibold",
      small: "text-sm font-medium leading-none",
      muted: "text-sm text-muted",
    },
  },
  defaultVariants: { variant: "default" },
});

type TextVariantProps = VariantProps<typeof textVariants>;

export interface TextProps
  extends React.ComponentPropsWithoutRef<typeof RNText>,
    TextVariantProps {}

/** Themed Text wrapper used by the ported tool cards (Tailwind classes via uniwind). */
export function Text({ className, variant = "default", ...props }: TextProps) {
  return (
    <RNText className={cn(textVariants({ variant }), className)} {...props} />
  );
}

export { textVariants };
