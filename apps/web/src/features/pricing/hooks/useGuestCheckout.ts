"use client";

import { useRouter } from "next/navigation";
import { useCallback, useState } from "react";
import { toast } from "@/lib/toast";
import { type CheckoutSource, pricingApi } from "../api/pricingApi";
import { GUEST_WELCOME_PATH } from "../constants";
import { readGuestCheckout, writeGuestCheckout } from "../lib/guestCheckout";

interface GuestCheckoutStart {
  isStarting: boolean;
  start: (source: CheckoutSource) => Promise<void>;
}

/** Sends a visitor with no account straight to Pro monthly checkout; they sign up after paying. */
export function useGuestCheckout(): GuestCheckoutStart {
  const router = useRouter();
  const [isStarting, setIsStarting] = useState(false);

  const start = useCallback(
    async (source: CheckoutSource) => {
      // Already paid and not yet claimed: finish that one, never charge twice.
      if (readGuestCheckout()?.returnedPaid) {
        router.push(GUEST_WELCOME_PATH);
        return;
      }
      setIsStarting(true);
      try {
        const checkout = await pricingApi.createGuestCheckout({
          billing_cycle: "monthly",
          source,
        });
        writeGuestCheckout({
          sessionId: checkout.checkout_session_id,
          claimToken: checkout.claim_token,
          returnedPaid: false,
        });
        window.location.assign(checkout.checkout_url);
      } catch (error) {
        console.error("Failed to start guest checkout:", error);
        toast.error("Couldn't open checkout. Please try again.");
        setIsStarting(false);
      }
    },
    [router],
  );

  return { isStarting, start };
}
