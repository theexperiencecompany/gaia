"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { usePricingCardCta } from "../hooks/usePricingCardCta";
import type { PlanViewerState, WebCheckoutSource } from "../types";
import { CheckoutConfirming } from "./CheckoutConfirming";

interface PricingCardCtaProps {
  price: number;
  durationIsMonth: boolean;
  planId?: string;
  planViewerState: PlanViewerState;
  checkoutSource?: WebCheckoutSource;
  className?: string;
}

export function PricingCardCta({
  price,
  durationIsMonth,
  planId,
  planViewerState,
  checkoutSource,
  className = "px-6 pb-4",
}: Readonly<PricingCardCtaProps>) {
  const {
    buttonText,
    isCtaDisabled,
    isConfirmingPayment,
    isCheckoutLate,
    paymentError,
    onGetStarted,
  } = usePricingCardCta({
    price,
    durationIsMonth,
    planId,
    planViewerState,
    checkoutSource,
  });

  return (
    <div className={className}>
      {paymentError && (
        <div className="mb-3 rounded-xl bg-danger-soft p-3">
          <p className="text-sm text-danger">{paymentError}</p>
        </div>
      )}
      <PaidPlanCta
        buttonText={buttonText}
        isCtaDisabled={isCtaDisabled}
        isCheckoutLate={isCheckoutLate}
        isConfirmingPayment={isConfirmingPayment}
        onGetStarted={onGetStarted}
      />
    </div>
  );
}

interface PaidPlanCtaProps {
  buttonText: string;
  isCtaDisabled: boolean;
  isCheckoutLate: boolean;
  isConfirmingPayment: boolean;
  onGetStarted: () => void;
}

function PaidPlanCta({
  buttonText,
  isCtaDisabled,
  isCheckoutLate,
  isConfirmingPayment,
  onGetStarted,
}: Readonly<PaidPlanCtaProps>) {
  if (isConfirmingPayment)
    return <CheckoutConfirming isLate={isCheckoutLate} />;
  return (
    <GaiaButton fullWidth onPress={onGetStarted} isDisabled={isCtaDisabled}>
      {buttonText}
    </GaiaButton>
  );
}
