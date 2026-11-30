import { BotBubble } from "./onboardingBubbles";
import { CtaButton } from "./onboardingControls";
import {
  FINISH_CTA_LABEL,
  FINISH_FAILED_MESSAGE,
  FINISH_RETRY_LABEL,
  FINISHING_MESSAGE,
} from "./onboardingCopy";
import {
  type OnboardingH,
  OnboardingMessage,
  type OnboardingModel,
  type OnboardingStage,
} from "./onboardingModel";
import { BUTTON_FLAT_WARNING_SM } from "./onboardingStyles";

export const ChatStage = (h: OnboardingH, model: OnboardingModel) => {
  const failed = model.submissionError !== null;
  return h.div().children(
    h.div.class("mt-4 flex flex-col gap-3").children(
      BotBubble(h, [failed ? FINISH_FAILED_MESSAGE : FINISHING_MESSAGE]),
      failed || !model.submitting
        ? null
        : h.div
            .attr("aria-label", "Finishing setup")
            .class(
              "relative inline-flex flex-col gap-2 items-center justify-center sm:ml-10.75",
            )
            .children(
              h.div
                .class("relative flex translate-y-2/4 w-5 h-5")
                .children(
                  [0, 1, 2].map((index) =>
                    h.i
                      .key(`dot-${index}`)
                      .attr("style", `--dot-index:${index}`)
                      .class(
                        "relative rounded-full mx-auto size-1 bg-default animate-blink spinner-dot-blink-animation",
                      ),
                  ),
                ),
            ),
    ),
  );
};

export const devSkip = (h: OnboardingH, model: OnboardingModel) => {
  if (process.env.NODE_ENV !== "development") return null;
  const running = model.devSkipping;
  return h.div.class("fixed bottom-4 left-4 z-50").children(
    h.button
      .disabled(running)
      .class(
        `${BUTTON_FLAT_WARNING_SM}${running ? " opacity-disabled pointer-events-none" : ""}`,
      )
      .on("click", () => OnboardingMessage.PressedDevSkip())
      .children("Skip onboarding (dev only)"),
  );
};

export const Composer = (
  h: OnboardingH,
  model: OnboardingModel,
  stage: OnboardingStage,
) => {
  if (stage !== "chat" || model.submitting) return null;
  return h.div.class("flex justify-center pb-16 sm:pb-6").children(
    CtaButton(h, {
      label:
        model.submissionError === null ? FINISH_CTA_LABEL : FINISH_RETRY_LABEL,
      onClick: () => OnboardingMessage.SubmittedOnboarding(),
    }),
  );
};
