"use client";

import { RedirectType, redirect, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { pricingApi } from "../api/pricingApi";
import {
  DODO_RETURN_PARAM,
  stripCheckoutReturnParams,
} from "../lib/dodoReturnUrl";
import {
  clearGuestCheckout,
  type GuestCheckout,
  markGuestCheckoutPaid,
  readGuestCheckout,
} from "../lib/guestCheckout";
import {
  retryDelays,
  verifyPaymentWithRetry,
} from "../utils/verifyPaymentWithRetry";
import { useUserSubscriptionStatus } from "./usePricing";

export type GuestClaimPhase =
  | "loading"
  | "nothingToClaim"
  | "needsAccount"
  | "claiming"
  | "notPaid"
  | "failed";

/** The charge outcomes Dodo reports that mean no money was taken. */
const UNPAID_STATUSES = ["failed", "cancelled"];

/** How long a claim waits on Dodo to settle a charge it already reported back. */
const CLAIM_BUDGET_MS = 20_000;

/**
 * What /welcome shows. Signed out: ask for an account. Signed in: claim the
 * payment, then hand over to onboarding, which sees a paid account.
 */
export function useGuestCheckoutClaim(): {
  phase: GuestClaimPhase;
  retry: () => void;
  /** Leave a claim that keeps failing to support, so it never locks them out of the app. */
  skip: () => void;
} {
  const router = useRouter();
  const userId = useCurrentUser()?.user_id;
  const { refetch: refetchSubscription } = useUserSubscriptionStatus();
  const [checkout, setCheckout] = useState<GuestCheckout | null>(null);
  const [phase, setPhase] = useState<GuestClaimPhase>("loading");
  // StrictMode re-runs effects; one claim at a time.
  const claiming = useRef(false);

  useEffect(() => {
    const status = new URLSearchParams(window.location.search).get(
      DODO_RETURN_PARAM.status,
    );
    stripCheckoutReturnParams();
    if (status && UNPAID_STATUSES.includes(status)) {
      setPhase("notPaid");
      return;
    }
    if (status) markGuestCheckoutPaid();
    const stored = readGuestCheckout();
    if (stored) setCheckout(stored);
    else setPhase("nothingToClaim");
  }, []);

  const claim = useCallback(async () => {
    if (!checkout || claiming.current) return;
    claiming.current = true;
    setPhase("claiming");
    try {
      const result = await verifyPaymentWithRetry(
        () =>
          pricingApi.claimGuestCheckout({
            checkout_session_id: checkout.sessionId,
            claim_token: checkout.claimToken,
          }),
        // Never came back from Dodo paid: one answer settles it.
        { delays: checkout.returnedPaid ? retryDelays(CLAIM_BUDGET_MS) : [] },
      );
      if (!result.payment_completed && checkout.returnedPaid) {
        setPhase("failed");
        return;
      }
      clearGuestCheckout();
      await refetchSubscription();
      router.replace("/onboarding");
    } catch (error) {
      console.error("Failed to claim guest checkout:", error);
      setPhase("failed");
    } finally {
      claiming.current = false;
    }
  }, [checkout, refetchSubscription, router]);

  useEffect(() => {
    if (!checkout) return;
    if (userId) void claim();
    else setPhase("needsAccount");
  }, [checkout, userId, claim]);

  const skip = useCallback(() => {
    clearGuestCheckout();
    router.replace("/onboarding");
  }, [router]);

  // The app's own guards know where a visitor with no payment belongs.
  if (phase === "nothingToClaim") redirect("/onboarding", RedirectType.replace);

  return { phase, retry: () => void claim(), skip };
}
