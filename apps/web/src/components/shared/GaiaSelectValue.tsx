"use client";

import { Select } from "@heroui/react";
import { type TextTone, toneVariants } from "@shared/cards/tone";
import type { ComponentProps } from "react";

interface GaiaSelectValueProps
  extends Omit<ComponentProps<typeof Select.Value>, "className"> {
  tone?: TextTone;
  className?: string;
}

/** Select.Value showing the selected item's textValue, as v2's trigger did; v3 renders the item's full content. */
export function GaiaSelectValue({
  children = ({ isPlaceholder, defaultChildren, selectedText }) =>
    isPlaceholder ? defaultChildren : selectedText,
  tone,
  className,
  ...props
}: Readonly<GaiaSelectValueProps>) {
  return (
    <Select.Value {...props} className={toneVariants({ tone, className })}>
      {children}
    </Select.Value>
  );
}
