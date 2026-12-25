"use client";

import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { cn } from "@/lib/utils";

/** To the ask before or after this one; also the left and right arrow keys. */
export function StepButton({
  label,
  onStep,
  size = "md",
  className,
  children,
}: {
  label: string;
  /** Unset at either end of the list. */
  onStep?: () => void;
  size?: "sm" | "md";
  className?: string;
  children: ReactNode;
}) {
  return (
    <GaiaButton
      isIconOnly
      size={size}
      shape="pill"
      variant={size === "sm" ? "quiet" : "default-solid"}
      aria-label={label}
      isDisabled={!onStep}
      onPress={onStep}
      className={cn(size === "md" && "size-11 min-w-11", className)}
    >
      {children}
    </GaiaButton>
  );
}
