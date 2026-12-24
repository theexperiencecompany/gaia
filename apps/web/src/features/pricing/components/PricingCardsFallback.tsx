"use client";

import { Skeleton } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";
import { GaiaButton } from "@/components/shared/GaiaButton";

/** The cards a loading grid stands in for: Pro, then Enterprise beside it. */
const PLACEHOLDER_TIERS = ["pro", "enterprise"] as const;

export type PricingCardsFallbackState = "loading" | "error" | "empty";

interface PricingCardsFallbackProps {
  state: PricingCardsFallbackState;
  /** Mirrors PricingCards: without Enterprise the grid is one card wide. */
  hideEnterprise: boolean;
}

/** What stands in for the pricing grid until there are plans to show. */
export function PricingCardsFallback({
  state,
  hideEnterprise,
}: Readonly<PricingCardsFallbackProps>) {
  if (state === "loading") {
    // One placeholder per card the grid will show, stacked on a phone, so
    // nothing jumps when the plans land.
    const tiers = hideEnterprise
      ? PLACEHOLDER_TIERS.slice(0, 1)
      : PLACEHOLDER_TIERS;
    const grid =
      tiers.length === 1 ? "max-w-sm" : "max-w-sm sm:max-w-2xl sm:grid-cols-2";
    return (
      <div className={`mx-auto grid w-full grid-cols-1 gap-3 ${grid}`}>
        {tiers.map((tier) => (
          <Skeleton key={tier} className="h-[28rem] w-full rounded-2xl" />
        ))}
      </div>
    );
  }

  if (state === "error") {
    return (
      <div
        className={surfaceVariants({
          tone: "panel",
          size: "lg",
          className:
            "mx-auto flex w-full max-w-sm flex-col items-center gap-3 text-center",
        })}
      >
        <p className="text-sm text-danger">
          Unable to load pricing plans. Please refresh the page or try again
          later.
        </p>
        <GaiaButton
          variant="danger-soft"
          onPress={() => window.location.reload()}
        >
          Refresh page
        </GaiaButton>
      </div>
    );
  }

  return (
    <div
      className={surfaceVariants({
        size: "lg",
        className: "mx-auto w-full max-w-sm text-center",
      })}
    >
      <p className="text-sm text-ink-muted">
        No pricing plans available at the moment.
      </p>
    </div>
  );
}
