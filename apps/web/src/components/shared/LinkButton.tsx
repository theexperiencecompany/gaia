"use client";

import NextLink from "next/link";
import type { ComponentProps } from "react";
import { Focusable } from "react-aria-components";

import { buttonVariants } from "./buttonVariants";
import type { ButtonVariants } from "./buttonVariants.types";

type LinkButtonProps = Omit<ComponentProps<typeof NextLink>, "className"> &
  ButtonVariants & { className?: string };

/**
 * A link styled as a HeroUI button: HeroUI's documented routing pattern, button variants on a Next.js link.
 * Focusable hands the link React Aria's trigger props, so a Tooltip around it opens like one around a Button.
 */
export function LinkButton({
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
  prefetch,
  ...linkProps
}: LinkButtonProps) {
  // In dev, disable viewport auto-prefetch so sidebar links don't compile 7+
  // heavy routes concurrently on first load; production keeps full prefetching.
  const effectivePrefetch =
    prefetch ?? (process.env.NODE_ENV === "development" ? false : undefined);

  return (
    <Focusable>
      <NextLink
        prefetch={effectivePrefetch}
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
        {...linkProps}
      />
    </Focusable>
  );
}
