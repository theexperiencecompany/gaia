import {
  APP_COST_LINE,
  PLANS_SOON_LINES,
  paymentIntroLines,
  STILL_NO_PLAN_MESSAGE,
} from "@gaia/shared/onboarding/copy";
import { QuietButton } from "@/features/onboarding/components/QuietButton";
import { StepFrame } from "@/features/onboarding/components/StepFrame";
import type { Asking } from "@/features/onboarding/hooks/useAsking";
import { MainButton } from "@/ui/MainButton";
import { useOpenPlans } from "./useOpenPlans";
import { useSellsPro } from "./usePlanOptions";

const CHECK_AGAIN = "Check again";

interface PaymentStepProps {
  titleTop: number;
  firstName?: string;
  /** Looking at their plan again, and whether that is under way. */
  planCheck: Asking;
  onSignOut: () => void;
  onContactSupport: () => void;
}

/** Onboarding's plan step, for someone without one. */
export function PaymentStep({
  titleTop,
  firstName,
  planCheck: { isWaiting, attempt, ask },
  onSignOut,
  onContactSupport,
}: PaymentStepProps) {
  const sellsPro = useSellsPro();
  const openPlans = useOpenPlans();
  const firstLines = sellsPro
    ? paymentIntroLines(firstName, APP_COST_LINE)
    : PLANS_SOON_LINES;
  return (
    <StepFrame
      titleTop={titleTop}
      title="Your plan"
      line={
        attempt > 0 && !isWaiting ? STILL_NO_PLAN_MESSAGE : firstLines.join(" ")
      }
      footer={
        <>
          {sellsPro ? (
            <>
              <MainButton
                testID="onboarding-see-plans"
                label="See plans"
                onPress={() => openPlans("mobile_onboarding")}
              />
              <QuietButton
                testID="onboarding-check-plan"
                label={isWaiting ? "Looking for your plan" : CHECK_AGAIN}
                onPress={() => {
                  if (!isWaiting) ask();
                }}
              />
            </>
          ) : (
            <MainButton
              testID="onboarding-check-plan"
              label={isWaiting ? "Looking for your plan" : CHECK_AGAIN}
              isDisabled={isWaiting}
              onPress={ask}
            />
          )}
          <QuietButton label="Use another account" onPress={onSignOut} />
          <QuietButton label="Contact support" onPress={onContactSupport} />
        </>
      }
    />
  );
}
