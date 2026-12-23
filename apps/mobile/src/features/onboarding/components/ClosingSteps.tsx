import {
  ANSWERS_SAVED_LINE,
  FINISH_CTA_LABEL,
  FINISH_FAILED_MESSAGE,
  FINISH_RETRY_LABEL,
  FINISHING_MESSAGE,
  PLAN_CHECK_FAILED_MESSAGE,
  PLANS_SOON_LINES,
} from "@gaia/shared/onboarding/copy";
import type { OnboardingSubmission } from "@gaia/shared/onboarding/hooks/useSubmission";
import type { PlanStatus } from "../onboarding-ports";
import { OnboardingButton } from "./OnboardingButton";
import { Tray } from "./Tray";

/** What GAIA says while the plan is what stands between them and the chat. */
export function planTurn({ state }: PlanStatus): readonly string[] | null {
  if (state === "failed") return [PLAN_CHECK_FAILED_MESSAGE];
  return state === "none" ? PLANS_SOON_LINES : null;
}

/** What GAIA says on the way into the first chat. */
export function finishTurn({
  status,
}: OnboardingSubmission): readonly string[] {
  if (status === "error") return [FINISH_FAILED_MESSAGE];
  return [status === "idle" ? ANSWERS_SAVED_LINE : FINISHING_MESSAGE];
}

interface PlanTrayProps {
  plan: PlanStatus;
  onSignOut: () => void;
  onContactSupport: () => void;
}

/** Stands in until plans can be bought in the app. It never points at a purchase elsewhere. */
export function PlanTray({ plan, onSignOut, onContactSupport }: PlanTrayProps) {
  return (
    <Tray
      footer={
        <>
          <OnboardingButton
            testID="onboarding-check-plan"
            label={plan.state === "failed" ? FINISH_RETRY_LABEL : "Check again"}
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
  );
}

/** Nothing is sent without this tap. */
export function FinishTray({
  submission: { status, submit },
}: {
  submission: OnboardingSubmission;
}) {
  return (
    <Tray
      footer={
        <OnboardingButton
          testID="onboarding-finish"
          label={status === "error" ? FINISH_RETRY_LABEL : FINISH_CTA_LABEL}
          isBusy={status === "pending" || status === "success"}
          onPress={submit}
        />
      }
    />
  );
}
