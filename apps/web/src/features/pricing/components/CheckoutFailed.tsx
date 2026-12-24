"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { GaiaButton } from "@/components/shared/GaiaButton";

import { CHECKOUT_DECLINED_COPY } from "../constants";

interface CheckoutFailedProps {
  /** Dodo reported the charge failed (vs. we simply never heard back). */
  declined: boolean;
  onRetry: () => void;
}

/** What replaces the confirming spinner when a checkout ends without a
 *  subscription: the card was declined, or nothing landed inside the budget. */
export function CheckoutFailed({
  declined,
  onRetry,
}: Readonly<CheckoutFailedProps>) {
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        className: "flex flex-col items-center gap-3 text-center",
      })}
    >
      <p className="text-sm font-normal">
        {declined
          ? CHECKOUT_DECLINED_COPY.heading
          : "We couldn't confirm your payment."}
      </p>
      <p className="text-balance text-xs font-light text-ink-muted">
        {declined
          ? CHECKOUT_DECLINED_COPY.body
          : "If you were charged, everything unlocks the moment it lands. You can also just try again."}
      </p>
      <GaiaButton
        size="sm"
        className="font-medium"
        onPress={onRetry}
        variant="primary"
      >
        Try again
      </GaiaButton>
    </div>
  );
}
