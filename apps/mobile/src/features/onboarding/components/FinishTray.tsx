import {
  ANSWERS_SAVED_LINE,
  FINISH_CTA_LABEL,
  FINISH_FAILED_MESSAGE,
  FINISH_RETRY_LABEL,
  FINISHING_MESSAGE,
} from "@gaia/shared/onboarding/copy";
import type { OnboardingSubmission } from "@gaia/shared/onboarding/hooks/useSubmission";
import { OnboardingButton } from "./OnboardingButton";
import { Tray } from "./Tray";

/** What GAIA says on the way into the first chat. */
export function finishTurn({
  status,
}: OnboardingSubmission): readonly string[] {
  if (status === "error") return [FINISH_FAILED_MESSAGE];
  return [status === "idle" ? ANSWERS_SAVED_LINE : FINISHING_MESSAGE];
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
