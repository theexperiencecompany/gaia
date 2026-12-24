import {
  PLANS_SOON_LINES,
  STILL_NO_PLAN_MESSAGE,
} from "@gaia/shared/onboarding/copy";
import { QuietButton } from "@/features/onboarding/components/QuietButton";
import { StepFrame } from "@/features/onboarding/components/StepFrame";
import type { Asking } from "@/features/onboarding/hooks/useAsking";
import { MainButton } from "@/ui/MainButton";

interface PaymentStepProps {
  titleTop: number;
  /** Looking at their plan again, and whether that is under way. */
  planCheck: Asking;
  onSignOut: () => void;
  onContactSupport: () => void;
}

/**
 * Onboarding's plan step, for someone without one. Buying a plan in the app replaces this
 * whole file, and the words saying it cannot be done go with it.
 */
export function PaymentStep({
  titleTop,
  planCheck: { isWaiting, attempt, ask },
  onSignOut,
  onContactSupport,
}: PaymentStepProps) {
  return (
    <StepFrame
      titleTop={titleTop}
      title="Your plan"
      line={
        attempt > 0 && !isWaiting
          ? STILL_NO_PLAN_MESSAGE
          : PLANS_SOON_LINES.join(" ")
      }
      footer={
        <>
          <MainButton
            testID="onboarding-check-plan"
            label={isWaiting ? "Looking for your plan" : "Check again"}
            isDisabled={isWaiting}
            onPress={ask}
          />
          <QuietButton label="Use another account" onPress={onSignOut} />
          <QuietButton label="Contact support" onPress={onContactSupport} />
        </>
      }
    />
  );
}
