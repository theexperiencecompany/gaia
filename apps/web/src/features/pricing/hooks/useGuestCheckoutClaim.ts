"use client";

import { RedirectType, redirect, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import type { PaymentVerificationResponse } from "../api/pricingApi";
import { pricingApi } from "../api/pricingApi";
import {
  DODO_RETURN_PARAM,
  GUEST_CLAIM_PARAM,
  stripCheckoutReturnParams,
} from "../lib/dodoReturnUrl";
import {
  addGuestCheckoutProof,
  clearGuestCheckout,
  type GuestCheckout,
  type GuestCheckoutProof,
  readGuestCheckout,
  setGuestCheckoutStatus,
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

/** Claims the first proof that is paid. One that errors never hides another that works. */
async function claimAny(
  proofs: GuestCheckoutProof[],
): Promise<PaymentVerificationResponse> {
  const errors: unknown[] = [];
  let unpaid: PaymentVerificationResponse | null = null;
  for (const proof of proofs) {
    try {
      const result = await pricingApi.claimGuestCheckout({
        checkout_session_id: proof.sessionId,
        claim_token: proof.claimToken,
      });
      if (result.payment_completed) return result;
      unpaid = result;
    } catch (error) {
      errors.push(error);
    }
  }
  if (errors.length > 0 || !unpaid) throw errors[0];
  return unpaid;
}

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
  // StrictMode re-runs effects: the return URL is read once, and one claim runs at a time.
  const returnRead = useRef(false);
  const claiming = useRef(false);

  useEffect(() => {
    if (returnRead.current) return;
    returnRead.current = true;
    const params = new URLSearchParams(window.location.search);
    const status = params.get(DODO_RETURN_PARAM.status);
    const emailedToken = params.get(GUEST_CLAIM_PARAM);
    if (emailedToken) {
      addGuestCheckoutProof(
        { sessionId: null, claimToken: emailedToken },
        "paid",
      );
    }
    stripCheckoutReturnParams([GUEST_CLAIM_PARAM]);
    if (status && UNPAID_STATUSES.includes(status)) {
      setPhase("notPaid");
      return;
    }
    if (status) setGuestCheckoutStatus("paid");
    const stored = readGuestCheckout();
    if (stored) setCheckout(stored);
    else setPhase("nothingToClaim");
  }, []);

  const claim = useCallback(async () => {
    if (!checkout || claiming.current) return;
    claiming.current = true;
    setPhase("claiming");
    const isPaid = checkout.status === "paid";
    try {
      const result = await verifyPaymentWithRetry(
        () => claimAny(checkout.proofs),
        // Never came back from Dodo paid: ask once, don't make them wait.
        { delays: isPaid ? retryDelays(CLAIM_BUDGET_MS) : [] },
      );
      if (!result.payment_completed) {
        if (isPaid) {
          setPhase("failed");
          return;
        }
        // It may still be paid in another tab, so the proof stays.
        setGuestCheckoutStatus("setAside");
        router.replace("/onboarding");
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
    setGuestCheckoutStatus("setAside");
    router.replace("/onboarding");
  }, [router]);

  // The app's own guards know where a visitor with no payment belongs.
  if (phase === "nothingToClaim") redirect("/onboarding", RedirectType.replace);

  return { phase, retry: () => void claim(), skip };
}
