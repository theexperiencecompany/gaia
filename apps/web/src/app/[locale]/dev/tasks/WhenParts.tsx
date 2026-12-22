"use client";

import type { ReactNode } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";

/** Every field in the editor: 36px tall, 12px corners, one step darker than the popover. */
export const EDITOR_FIELD = inputVariants({ variant: "sunken" });

/** A quiet text action under a field, on the same 4px inset as the field labels. */
export function TextAction({
  onPress,
  children,
}: {
  onPress: () => void;
  children: ReactNode;
}) {
  return (
    <GaiaButton
      size="sm"
      variant="text"
      inset="snug"
      tone="faint"
      hoverTone="bright"
      onPress={onPress}
      className="h-7 min-w-0 justify-start text-[13px]"
    >
      {children}
    </GaiaButton>
  );
}

/** A setting: its name on the left, its control on the right, on one 36px line unless the control grows. */
export function Field({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="flex min-h-9 items-center justify-between gap-3">
      <span className="self-start pl-1 text-[13px] leading-9 text-zinc-400">
        {label}
      </span>
      {children}
    </div>
  );
}
