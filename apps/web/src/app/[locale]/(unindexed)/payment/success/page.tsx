"use client";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";
import "../../../../styles/marketing.css";

import {
  Alert02Icon,
  CheckmarkCircle02Icon,
  CircleArrowRight02Icon,
  RedoIcon,
} from "@icons";
import * as m from "motion/react-m";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import {
  isUnauthorized,
  useCurrentUser,
} from "@/features/auth/hooks/useCurrentUser";
import { readInterruptedLink } from "@/features/auth/utils/interruptedLink";
import { loginHref } from "@/features/auth/utils/loginHref";
import { PaymentBackdrop } from "@/features/pricing/components/PaymentBackdrop";
import { PostPaymentReceipt } from "@/features/pricing/components/PostPaymentReceipt";
import { LAST_CHECKOUT_PRODUCT_KEY } from "@/features/pricing/constants";
import { useDodoPayments } from "@/features/pricing/hooks/useDodoPayments";
import { usePricing } from "@/features/pricing/hooks/usePricing";
import { useReceiptPrinterStage } from "@/features/pricing/hooks/useReceiptPrinterStage";
import {
  DODO_RETURN_PARAM,
  stripCheckoutReturnParams,
} from "@/features/pricing/lib/dodoReturnUrl";
import { buildReceiptDetails } from "@/features/pricing/utils/receiptDetails";
import { verifyPaymentWithRetry } from "@/features/pricing/utils/verifyPaymentWithRetry";
import UseCreateConfetti from "@/hooks/ui/useCreateConfetti";
import { track } from "@/lib/analytics";

type PaymentStatus = "verifying" | "success" | "error";

/** Why a verified-looking return ended without a subscription. */
type VerificationFailureReason = "confirmation_timeout" | "verification_error";

const trackFailure = (reason: VerificationFailureReason): void => {
  track("subscription:failed", {
    source: "payment_success_page",
    reason,
  });
};

export default function PaymentSuccessPage() {
  const router = useRouter();
  // A hint the server verifies against Dodo, which recovers a payer whose
  // webhook never landed. Read once: the query also carries the customer's
  // email, and is stripped on mount.
  const searchParams = useSearchParams();
  const [subscriptionId] = useState(
    () => searchParams.get(DODO_RETURN_PARAM.subscriptionId) ?? undefined,
  );
  useEffect(() => {
    stripCheckoutReturnParams();
  }, []);
  const { plans, subscriptionStatus, verifyPayment } = usePricing();
  const { createSubscriptionAndRedirect, isLoading: isRestarting } =
    useDodoPayments();
  const user = useCurrentUser();

  // Send the user straight to onboarding when we already know it's incomplete,
  // so they don't land on /c and get bounced by the onboarding guard a couple
  // seconds later (once the user-info fetch resolves). Default to chat.
  const isMidOnboarding = !!user?.onboarding && !user.onboarding.completed;
  // Onboarding also hands them on to a link it interrupted.
  const continueDestination =
    isMidOnboarding || readInterruptedLink() ? "/onboarding" : "/c";

  const [status, setStatus] = useState<PaymentStatus>("verifying");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [lastProductId, setLastProductId] = useState<string | null>(null);
  const hasVerified = useRef(false);

  // The remembered checkout product is browser-only state; read it after mount
  // so the server-rendered pass doesn't touch localStorage.
  useEffect(() => {
    setLastProductId(localStorage.getItem(LAST_CHECKOUT_PRODUCT_KEY));
  }, []);

  const printerStage = useReceiptPrinterStage(status === "success");

  useEffect(() => {
    // Verified once per load via `hasVerified` alone — deliberately no
    // cancel-on-cleanup flag, since StrictMode's double-invoke would cancel
    // the single run while the ref blocks the replacement, stranding the spinner.
    if (hasVerified.current) return;
    hasVerified.current = true;

    // The Dodo redirect can beat the webhook, so a single "not completed" is
    // not a failure: retry with growing delays while the printer shows
    // "Processing your order", and only then give up.
    verifyPaymentWithRetry(() => verifyPayment(subscriptionId))
      .then((result) => {
        if (result.payment_completed) {
          setStatus("success");
          return;
        }
        // Client-only by necessity (like `useCheckoutReturn`): a webhook
        // that never lands produces no server-side event, so without this
        // capture the funnel never sees a paying customer's failed confirmation.
        trackFailure("confirmation_timeout");
        setStatus("error");
        setErrorMessage(
          "We haven't received your payment confirmation yet. You can try checking out again.",
        );
      })
      .catch((error: unknown) => {
        // They paid, but their session ended on the way back: sign in, then verify.
        if (isUnauthorized(error)) {
          const query = subscriptionId
            ? `?${new URLSearchParams({ [DODO_RETURN_PARAM.subscriptionId]: subscriptionId })}`
            : "";
          router.replace(loginHref(`/payment/success${query}`));
          return;
        }
        console.error("Payment verification failed:", error);
        // Every attempt failed — a network the server never heard from, or a
        // verify that kept erroring. Same reason it belongs here.
        trackFailure("verification_error");
        setStatus("error");
        setErrorMessage(
          "We couldn't verify your payment. Please try checking out again.",
        );
      });
  }, [verifyPayment, subscriptionId, router]);

  // Celebrate an active subscription — confetti fires as the receipt starts
  // printing.
  useEffect(() => {
    if (status !== "success") return;
    const interval = UseCreateConfetti(3500);
    return () => {
      if (interval) clearInterval(interval);
    };
  }, [status]);

  // Restart checkout for the plan the user last tried. Mid-onboarding the
  // checkout lives in the wizard, so that is where a retry goes; otherwise
  // fall back to pricing.
  const handleTryAgain = () => {
    if (isMidOnboarding) {
      router.push("/onboarding");
      return;
    }
    const productId = localStorage.getItem(LAST_CHECKOUT_PRODUCT_KEY);
    if (productId)
      createSubscriptionAndRedirect(productId, { source: "payment_retry" });
    else router.push("/pricing");
  };

  const previewPlan = plans.find(
    (plan) => plan.dodo_product_id === lastProductId,
  );
  const receipt = buildReceiptDetails(subscriptionStatus, previewPlan);

  return (
    <div className="relative flex min-h-screen items-center justify-center px-4 pt-24 pb-16">
      <PaymentBackdrop />

      {status !== "error" && (
        <div className="relative z-10 mt-8 w-full max-w-sm">
          <div className="rounded-3xl bg-glass p-8 text-center backdrop-blur-2xl">
            {status === "verifying" ? (
              <>
                <div className="mb-5 flex justify-center">
                  <MascotSpinner />
                </div>
                <h1 className="mb-2 text-xl font-semibold text-ink-strong">
                  Verifying payment
                </h1>
                <p className="text-balance text-sm font-light text-ink-muted">
                  Hang tight while we confirm your payment with Dodo.
                </p>
              </>
            ) : (
              <>
                <CheckmarkCircle02Icon className="mx-auto mb-5 size-16 text-accent" />
                <h1 className="mb-2 text-2xl font-semibold text-ink-strong">
                  Welcome to GAIA
                </h1>
                <p className="mb-6 text-balance text-sm font-light text-ink-muted">
                  You're all set, everything's unlocked. Let's go!
                </p>
                <GaiaButton
                  fullWidth
                  onPress={() => router.push(continueDestination)}
                >
                  {isMidOnboarding ? "Finish setting up" : "Continue to chat"}
                  <CircleArrowRight02Icon className="size-4" />
                </GaiaButton>
              </>
            )}
          </div>
          {status === "success" && (
            <m.div
              animate={{ opacity: 1, transform: "translateY(0px)" }}
              className="mt-6"
              initial={{ opacity: 0, transform: "translateY(8px)" }}
              transition={{ duration: 0.32, ease: [0.23, 1, 0.32, 1] }}
            >
              <PostPaymentReceipt
                billingPeriod={receipt.billingPeriod}
                amount={receipt.amount}
                currency={receipt.currency}
                nextBillingDate={receipt.nextBillingDate}
                planName={receipt.planName}
                purchasedAt={receipt.purchasedAt}
                customerEmail={user?.email || undefined}
                quantity={receipt.quantity}
                stage={printerStage}
                subscriptionRef={receipt.subscriptionRef}
              />
            </m.div>
          )}
        </div>
      )}

      {status === "error" && (
        <div className="relative z-10 w-full max-w-md rounded-3xl bg-glass p-8 text-center backdrop-blur-2xl">
          <div className="mx-auto mb-5 flex size-16 items-center justify-center rounded-full bg-danger-soft">
            <Alert02Icon className="size-8 text-danger" />
          </div>
          <h1 className="mb-2 text-2xl font-semibold text-ink-strong">
            Payment not completed
          </h1>
          <p className="mb-6 text-balance text-sm font-light text-ink-muted">
            {errorMessage ?? "Something went wrong with your payment."}
          </p>
          <div className="flex flex-col gap-2">
            <GaiaButton
              fullWidth
              onPress={handleTryAgain}
              isDisabled={isRestarting}
            >
              {isRestarting ? "Starting checkout" : "Try again"}
              {!isRestarting && <RedoIcon className="size-4" />}
            </GaiaButton>
            <GaiaButton
              variant="default-soft"
              className="w-full"
              onPress={() => router.push("/pricing")}
            >
              Back to pricing
            </GaiaButton>
          </div>
        </div>
      )}
    </div>
  );
}
