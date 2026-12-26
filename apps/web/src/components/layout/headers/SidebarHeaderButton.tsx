"use client";

import { Tooltip } from "@heroui/react";
import type { ComponentProps, ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";

const LOOK = {
  variant: "ghost",
  size: "sm",
  isIconOnly: true,
  tone: "muted",
  hoverTone: "ink",
} as const;

interface SidebarHeaderButtonProps
  extends Pick<
    ComponentProps<typeof GaiaButton>,
    "onPress" | "onHoverStart" | "onFocus" | "className"
  > {
  /** The icon. */
  children: ReactNode;
  tooltip: ReactNode;
  "aria-label": string;
}

/**
 * An icon in the app's top bar.
 *
 * Lives in its own module, not HeaderManager: HeaderManager imports every concrete
 * header, and those headers use this button, which would form an import cycle.
 */
export function SidebarHeaderButton({
  tooltip,
  ...props
}: Readonly<SidebarHeaderButtonProps>) {
  return (
    <Tooltip>
      <GaiaButton {...LOOK} {...props} />
      <Tooltip.Content>{tooltip}</Tooltip.Content>
    </Tooltip>
  );
}

/** The same icon, going to another page. */
export function SidebarHeaderLink({
  tooltip,
  ...props
}: Readonly<
  Pick<ComponentProps<typeof LinkButton>, "href" | "onClick" | "children"> & {
    tooltip: ReactNode;
    "aria-label": string;
  }
>) {
  return (
    <Tooltip>
      <LinkButton {...LOOK} {...props} />
      <Tooltip.Content>{tooltip}</Tooltip.Content>
    </Tooltip>
  );
}
