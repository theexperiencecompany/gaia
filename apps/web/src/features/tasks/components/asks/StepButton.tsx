"use client";

import { Kbd, Tooltip } from "@heroui/react";
import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { cn } from "@/lib/utils";

/** The arrow key that does the same. */
const KEYS = { Previous: "left", Next: "right" } as const;

/** To the ask before or after this one; also the left and right arrow keys. */
export function StepButton({
  label,
  onStep,
  size = "md",
  className,
  children,
}: {
  label: keyof typeof KEYS;
  /** Unset at either end of the list. */
  onStep?: () => void;
  /** sm is for a phone, which has no keys to tell of. */
  size?: "sm" | "md";
  className?: string;
  children: ReactNode;
}) {
  const button = (
    <GaiaButton
      isIconOnly
      size={size}
      variant={size === "sm" ? "quiet" : "default-soft"}
      aria-label={label}
      isDisabled={!onStep}
      onPress={onStep}
      className={cn(size === "md" && "size-11 min-w-11", className)}
    >
      {children}
    </GaiaButton>
  );
  if (size === "sm") return button;
  return (
    <Tooltip delay={300} closeDelay={0}>
      {button}
      <Tooltip.Content placement="top" className="flex items-center gap-2">
        {label}
        <Kbd>
          <Kbd.Abbr keyValue={KEYS[label]} />
        </Kbd>
      </Tooltip.Content>
    </Tooltip>
  );
}
