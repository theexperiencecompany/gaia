"use client";

import { Button, type ButtonProps } from "@heroui/react";
import type { TextTone } from "@shared/cards/tone";
import {
  buttonOverlayVariants,
  buttonVariants,
  isGaiaButtonFill,
} from "./buttonVariants";
import type {
  ButtonElevation,
  ButtonHoverTone,
  ButtonInset,
  GaiaButtonVariant,
} from "./buttonVariants.types";

type GaiaButtonProps = Omit<ButtonProps, "variant" | "className"> & {
  variant?: GaiaButtonVariant;
  tone?: TextTone;
  hoverTone?: ButtonHoverTone;
  inset?: ButtonInset;
  elevation?: ButtonElevation;
  isSelected?: boolean;
  className?: string;
};

/** HeroUI's Button with GAIA's extra variants; HeroUI's own variants pass straight through. */
export function GaiaButton({
  variant = "primary",
  tone = "default",
  hoverTone = "none",
  inset = "default",
  elevation = "none",
  isSelected = false,
  size,
  isIconOnly,
  fullWidth,
  className,
  ...props
}: GaiaButtonProps) {
  if (!isGaiaButtonFill(variant)) {
    return (
      <Button
        variant={variant}
        size={size}
        isIconOnly={isIconOnly}
        fullWidth={fullWidth}
        className={buttonOverlayVariants({
          tone,
          hoverTone,
          inset,
          elevation,
          isSelected,
          className,
        })}
        {...props}
      />
    );
  }
  return (
    <Button
      variant="ghost"
      size={size}
      isIconOnly={isIconOnly}
      fullWidth={fullWidth}
      className={buttonVariants({
        variant,
        tone,
        hoverTone,
        inset,
        elevation,
        isSelected,
        size,
        isIconOnly,
        fullWidth,
        className,
      })}
      {...props}
    />
  );
}
