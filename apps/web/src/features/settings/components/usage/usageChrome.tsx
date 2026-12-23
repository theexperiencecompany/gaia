"use client";

import { Tooltip } from "@heroui/react";
import { InformationCircleIcon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { overlayVariants } from "@/components/shared/controlVariants";
export const ACCENT = "var(--color-accent)"; // brand blue — capacity meters
export const HEALTHY = "var(--color-success)"; // green — the activity trend
export const NEAR = "var(--color-warning)"; // amber — approaching the limit

export const CARD = "rounded-2xl bg-panel";

export function InfoTip({ text }: { text: string }) {
  return (
    <Tooltip delay={150} closeDelay={0}>
      <Tooltip.Trigger
        render={(props) => (
          <span
            {...props}
            className="cursor-default text-ink-ghost transition-colors hover:text-ink-muted"
          />
        )}
      >
        <InformationCircleIcon size={15} />
      </Tooltip.Trigger>
      <Tooltip.Content
        placement="top"
        className={`max-w-64 text-xs shadow-floating ${overlayVariants({ surface: "raised" })} ${toneVariants({ tone: "body" })}`}
      >
        {text}
      </Tooltip.Content>
    </Tooltip>
  );
}
