import { PLANS_SOON_LINES } from "@gaia/shared/onboarding/copy";
import { OnboardingButton } from "@/features/onboarding/components/OnboardingButton";
import { PacedTurn } from "@/features/onboarding/components/PacedTurn";
import { StepBody } from "@/features/onboarding/components/StepBody";
import { Tray } from "@/features/onboarding/components/Tray";
import type { PlanStatus } from "@/features/onboarding/onboarding-ports";

const TURN = "payment";

interface PaymentStepProps {
  plan: PlanStatus;
  onSignOut: () => void;
  onContactSupport: () => void;
}

/**
 * Onboarding's plan step, for someone without one. Buying a plan in the app replaces this
 * whole file, and the words saying it cannot be done go with it.
 */
export function PaymentStep({
  plan,
  onSignOut,
  onContactSupport,
}: PaymentStepProps) {
  return (
    <StepBody
      revealKey={TURN}
      tray={
        <Tray
          footer={
            <>
              <OnboardingButton
                testID="onboarding-check-plan"
                label="Check again"
                isBusy={plan.isChecking}
                onPress={plan.check}
              />
              <OnboardingButton
                isQuiet
                label="Use another account"
                onPress={onSignOut}
              />
              <OnboardingButton
                isQuiet
                label="Contact support"
                onPress={onContactSupport}
              />
            </>
          }
        />
      }
    >
      <PacedTurn lines={PLANS_SOON_LINES} revealKey={TURN} />
    </StepBody>
  );
}
