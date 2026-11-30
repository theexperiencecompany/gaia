import { PROGRESS_TOTAL_STEPS } from "./onboardingCopy";
import {
  type OnboardingH,
  type OnboardingModel,
  type OnboardingStage,
  progressOf,
} from "./onboardingModel";

export const Progress = (
  h: OnboardingH,
  model: OnboardingModel,
  stage: OnboardingStage,
) => {
  const currentStep = progressOf(model, stage);
  return h.nav
    .attr("aria-label", "Onboarding progress")
    .class(
      "fixed top-0 right-0 left-0 z-50 mx-auto flex max-w-3xl items-center justify-center gap-2 px-4 py-4",
    )
    .children(
      Array.from({ length: PROGRESS_TOTAL_STEPS }, (_, index) => index).map(
        (index) => {
          const isCompleted = index < currentStep;
          const isCurrent = index === currentStep;
          const fill = isCompleted || isCurrent ? 1 : 0;
          return h.div
            .key(`onboarding-progress-step-${index}`)
            .attr("role", "progressbar")
            .attr("aria-valuemin", "0")
            .attr("aria-valuemax", "100")
            .attr(
              "aria-valuenow",
              isCompleted ? "100" : isCurrent ? "100" : "0",
            )
            .attr("aria-label", `Step ${index + 1} of ${PROGRESS_TOTAL_STEPS}`)
            .class(
              "relative h-0.5 flex-1 overflow-hidden rounded-full bg-zinc-800",
            )
            .children(
              h.div
                .attr("style", `transform:scaleX(${fill})`)
                .class("absolute inset-0 origin-left rounded-full bg-primary"),
            );
        },
      ),
    );
};
