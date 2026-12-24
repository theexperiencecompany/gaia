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
  ButtonVariants,
} from "./buttonVariants.types";
import type { Shape } from "./shape";

/** HeroUI's button variants plus GAIA's, closed: a misspelt or v2 variant is a type error. */
export type GaiaButtonVariant = NonNullable<ButtonVariants["variant"]>;

type GaiaButtonProps = Omit<ButtonProps, "variant" | "className"> & {
  variant?: GaiaButtonVariant;
  shape?: Shape;
  tone?: TextTone;
  hoverTone?: ButtonHoverTone;
  inset?: ButtonInset;
  elevation?: ButtonElevation;
  isSelected?: boolean;
  className?: string;
};

/** HeroUI's Button with GAIA's extra variants and shape; HeroUI's own variants pass straight through. */
export function GaiaButton({
  variant = "primary",
  shape = "default",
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
          shape,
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
        shape,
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
