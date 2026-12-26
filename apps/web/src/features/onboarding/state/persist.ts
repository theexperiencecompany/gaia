import { createOnboardingProgress } from "@shared/onboarding/state/persist";

export const onboardingProgress = createOnboardingProgress(() =>
  typeof window === "undefined" ? null : window.localStorage,
);

export const { loadPersisted, savePersisted, clearPersisted } =
  onboardingProgress;
