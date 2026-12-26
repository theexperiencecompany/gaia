"use client";

import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { IconTile } from "@/components/shared/IconTile";
import { LinkButton } from "@/components/shared/LinkButton";

export interface PromoBannerAction {
  label: string;
  icon?: ReactNode;
  href?: string;
  onPress?: () => void;
}

export interface PromoBannerProps {
  icon: ReactNode;
  title: string;
  description: string;
  primaryAction: PromoBannerAction;
  /** Quieter alternatives, shown before the primary action. */
  secondaryActions?: PromoBannerAction[];
}

/** Renders a promo action as a link button when it has an href, else a press button; a secondary action is v2's flat default. */
function renderAction(action: PromoBannerAction, isPrimary: boolean) {
  const variant = isPrimary ? "primary" : "default-soft";
  const href = action.href;

  if (href) {
    return (
      <LinkButton href={href} key={action.label} variant={variant}>
        {action.label}
        {action.icon}
      </LinkButton>
    );
  }

  return (
    <GaiaButton key={action.label} variant={variant} onPress={action.onPress}>
      {action.label}
      {action.icon}
    </GaiaButton>
  );
}

export function PromoBanner({
  icon,
  title,
  description,
  primaryAction,
  secondaryActions = [],
}: Readonly<PromoBannerProps>) {
  return (
    <div className="relative overflow-hidden rounded-3xl bg-panel">
      <div className="relative z-10 flex flex-wrap items-center justify-between gap-4 p-4">
        <div className="flex min-w-72 flex-1 items-center gap-4">
          <IconTile tone="accent" size="md">
            {icon}
          </IconTile>
          <div>
            <h3 className="text-lg font-medium text-ink-strong">{title}</h3>
            <p className="text-sm text-ink-muted">{description}</p>
          </div>
        </div>

        <div className="flex flex-wrap gap-3 sm:shrink-0">
          {secondaryActions.map((action) => renderAction(action, false))}
          {renderAction(primaryAction, true)}
        </div>
      </div>
    </div>
  );
}
