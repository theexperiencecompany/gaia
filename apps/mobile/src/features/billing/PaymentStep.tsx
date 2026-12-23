import {
  PLANS_SOON_LINES,
  STILL_NO_PLAN_MESSAGE,
} from "@gaia/shared/onboarding/copy";
import {
  type Asking,
  ClosingTurn,
} from "@/features/onboarding/components/ClosingTurn";
import { QuietLinks } from "@/features/onboarding/components/QuietLinks";

interface PaymentStepProps {
  /** Looking at their plan again, and whether that is under way. */
  planCheck: Asking;
  onSignOut: () => void;
  onContactSupport: () => void;
}

/**
 * Onboarding's plan step, for someone without one, drawn at the end of the conversation.
 * Buying a plan in the app replaces this whole file, and the words saying it cannot be done
 * go with it.
 */
export function PaymentStep({
  planCheck: { isWaiting, attempt, ask },
  onSignOut,
  onContactSupport,
}: PaymentStepProps) {
  const lines = attempt === 0 ? PLANS_SOON_LINES : [STILL_NO_PLAN_MESSAGE];
  return (
    <ClosingTurn
      revealKey={`payment-${attempt}`}
      lines={isWaiting ? null : lines}
      waitingLine="Still looking for your plan."
      action={{
        label: "Check again",
        testID: "onboarding-check-plan",
        onPress: ask,
      }}
    >
      <QuietLinks
        links={[
          { label: "Use another account", onPress: onSignOut },
          { label: "Contact support", onPress: onContactSupport },
        ]}
      />
    </ClosingTurn>
  );
}
