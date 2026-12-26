"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";

interface CheckoutConfirmingProps {
  /** Past the visible budget: the webhook is late, so say so rather than
   *  spinning silently. Polling continues underneath either way. */
  isLate: boolean;
}

/** Shown from the moment the Dodo overlay closes until the webhook lands. The
 *  webhook is the only thing that makes a subscription real, so this state —
 *  not the overlay's own events — is what stands between paying and paid. */
export function CheckoutConfirming({
  isLate,
}: Readonly<CheckoutConfirmingProps>) {
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        className: "flex flex-col items-center gap-3 text-center",
      })}
    >
      <MascotSpinner size="inline" />
      <p className="text-sm font-normal">Confirming your payment…</p>
      {isLate && (
        <p className="text-balance text-xs font-light text-ink-muted">
          This is taking longer than expected — your access unlocks the moment
          payment lands.
        </p>
      )}
    </div>
  );
}
