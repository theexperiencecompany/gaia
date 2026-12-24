import { Tooltip } from "@heroui/react";
import type { ReactNode } from "react";
import { overlayVariants } from "@/components/shared/controlVariants";

interface HintProps {
  text: string;
  className?: string;
  children: ReactNode;
}

/** Explains its content on hover; a phone, which cannot hover, shows the content alone. */
export function Hint({ text, className, children }: Readonly<HintProps>) {
  return (
    <Tooltip delay={0} closeDelay={0}>
      <Tooltip.Trigger className={className}>{children}</Tooltip.Trigger>
      <Tooltip.Content
        className={overlayVariants({ surface: "foreground" })}
        showArrow
      >
        {text}
      </Tooltip.Content>
    </Tooltip>
  );
}
