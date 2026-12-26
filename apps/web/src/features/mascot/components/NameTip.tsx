import { Tooltip } from "@heroui/react";
import type { ComponentProps } from "react";
import { Focusable } from "react-aria-components";
import { overlayVariants } from "@/components/shared/controlVariants";

const SHOWS_AFTER_MS = 150;

interface NameTipProps {
  name: string;
  /** The button it names. */
  children: ComponentProps<typeof Focusable>["children"];
}

/** Names a picture or a colour as the pointer rests on it. */
export function NameTip({ name, children }: Readonly<NameTipProps>) {
  return (
    <Tooltip delay={SHOWS_AFTER_MS} closeDelay={0}>
      <Focusable>{children}</Focusable>
      <Tooltip.Content className={overlayVariants()}>{name}</Tooltip.Content>
    </Tooltip>
  );
}
