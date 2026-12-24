import {
  APP_COST_LINE,
  PLANS_SOON_LINES,
  paymentIntroLines,
  STILL_NO_PLAN_MESSAGE,
} from "@gaia/shared/onboarding/copy";
import {
  type Asking,
  ClosingTurn,
} from "@/features/onboarding/components/ClosingTurn";
import { QuietLinks } from "@/features/onboarding/components/QuietLinks";
import { useOpenPlans } from "./useOpenPlans";
import { useSellsPro } from "./usePlanOptions";

const CHECK_AGAIN = "Check again";

interface PaymentStepProps {
  firstName?: string;
  /** Looking at their plan again, and whether that is under way. */
  planCheck: Asking;
  onSignOut: () => void;
  onContactSupport: () => void;
}

/** Onboarding's plan step, for someone without one, drawn at the end of the conversation. */
export function PaymentStep({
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
  const lines = attempt === 0 ? firstLines : [STILL_NO_PLAN_MESSAGE];
  return (
    <ClosingTurn
      revealKey={`payment-${attempt}`}
      lines={isWaiting ? null : lines}
      waitingLine="Still looking for your plan."
      action={
        sellsPro
          ? {
              label: "See plans",
              testID: "onboarding-see-plans",
              onPress: () => openPlans("mobile_onboarding"),
            }
          : {
              label: CHECK_AGAIN,
              testID: "onboarding-check-plan",
              onPress: ask,
            }
      }
    >
      <QuietLinks
        links={[
          ...(sellsPro ? [{ label: CHECK_AGAIN, onPress: ask }] : []),
          { label: "Use another account", onPress: onSignOut },
          { label: "Contact support", onPress: onContactSupport },
        ]}
      />
    </ClosingTurn>
  );
}
