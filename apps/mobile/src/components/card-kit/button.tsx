import { TEXT_TONE_CLASSES, type TextTone } from "@gaia/shared/cards/tone";
import type { ReactNode } from "react";
import { Linking } from "react-native";
import { cn } from "@/lib/utils";
import { Spinner } from "./loading";
import { Press } from "./press";

const BUTTON_FILLS = {
  primary: "bg-accent text-accent-foreground",
  secondary: "bg-control text-ink",
  tertiary: "bg-tint text-ink",
  danger: "bg-danger-solid text-on-dark",
  "danger-soft": "bg-danger-soft text-danger",
  "success-soft": "bg-success-soft text-success",
  "warning-soft": "bg-warning-soft text-warning",
  ghost: "text-ink",
  text: "min-h-0 min-w-0 px-2 py-1 text-ink",
  outline: "border border-line-strong text-ink",
  "default-soft": "bg-tint text-ink",
  "accent-soft": "bg-accent-soft text-accent",
  "default-solid": "bg-control text-ink",
  scrim: "bg-scrim/50 text-on-dark",
} as const;

/** A label grows with the text size; a fixed height would cut it in half. */
const BUTTON_SIZES = {
  sm: { label: "min-h-8 min-w-16 px-3 py-1 text-xs", icon: "size-8" },
  md: { label: "min-h-10 min-w-20 px-4 py-1.5 text-sm", icon: "size-10" },
} as const;

const SHAPES = {
  default: "rounded-xl",
  md: "rounded-xl",
  xl: "rounded-2xl",
  pill: "rounded-full",
} as const;

const INSETS = { default: "", tight: "px-2", none: "min-h-0 p-0" } as const;

interface ButtonLook {
  variant?: keyof typeof BUTTON_FILLS;
  size?: keyof typeof BUTTON_SIZES;
  shape?: keyof typeof SHAPES;
  tone?: TextTone;
  /** Web's colour under the pointer; a phone has none. */
  hoverTone?: string;
  inset?: keyof typeof INSETS;
  isIconOnly?: boolean;
  fullWidth?: boolean;
  className?: string;
  "aria-label"?: string;
  "aria-expanded"?: boolean;
  children?: ReactNode;
}

interface ButtonProps extends ButtonLook {
  isDisabled?: boolean;
  isPending?: boolean;
  onPress?: () => void;
}

export function Button({
  variant = "primary",
  size = "md",
  shape = "default",
  tone = "default",
  inset = "default",
  isIconOnly = false,
  fullWidth = false,
  isDisabled = false,
  isPending = false,
  hoverTone: _hoverTone,
  className,
  children,
  ...press
}: ButtonProps) {
  return (
    <Press
      disabled={isDisabled || isPending}
      className={cn(
        "flex items-center justify-center gap-2",
        BUTTON_SIZES[size][isIconOnly ? "icon" : "label"],
        SHAPES[shape],
        BUTTON_FILLS[variant],
        TEXT_TONE_CLASSES[tone],
        INSETS[inset],
        fullWidth && "w-full",
        isDisabled && "opacity-50",
        className,
      )}
      {...press}
    >
      {isPending && <Spinner size="sm" color="current" />}
      {children}
    </Press>
  );
}

/** Web opens a tab; the phone hands the address to the app that owns it, or the browser. */
export function LinkButton({
  href,
  target: _target,
  rel: _rel,
  ...look
}: ButtonLook & { href: string; target?: string; rel?: string }) {
  return <Button {...look} onPress={() => void Linking.openURL(href)} />;
}
