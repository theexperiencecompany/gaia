"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { toast } from "@/lib/toast";
import { type CheckoutSource, pricingApi } from "../api/pricingApi";
import { GUEST_WELCOME_PATH } from "../constants";
import { addGuestCheckoutProof, readGuestCheckout } from "../lib/guestCheckout";

interface GuestCheckoutStart {
  isStarting: boolean;
  start: (source: CheckoutSource) => Promise<void>;
}

/** Sends a visitor with no account straight to Pro monthly checkout; they sign up after paying. */
export function useGuestCheckout(): GuestCheckoutStart {
  const router = useRouter();
  const [isStarting, setIsStarting] = useState(false);

  // Back from Dodo can restore this page exactly as it was left: still starting.
  useEffect(() => {
    const onPageShow = (event: PageTransitionEvent) => {
      if (event.persisted) setIsStarting(false);
    };
    window.addEventListener("pageshow", onPageShow);
    return () => window.removeEventListener("pageshow", onPageShow);
  }, []);

  const start = useCallback(
    async (source: CheckoutSource) => {
      // Already paid and not yet claimed: finish that one, never charge twice.
      if (readGuestCheckout()?.status === "paid") {
        router.push(GUEST_WELCOME_PATH);
        return;
      }
      setIsStarting(true);
      try {
        const checkout = await pricingApi.createGuestCheckout({
          billing_cycle: "monthly",
          source,
        });
        addGuestCheckoutProof(
          {
            sessionId: checkout.checkout_session_id,
            claimToken: checkout.claim_token,
          },
          "open",
        );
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
