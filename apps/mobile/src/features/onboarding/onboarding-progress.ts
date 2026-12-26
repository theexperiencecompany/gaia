import {
  createOnboardingProgress,
  type OnboardingStore,
} from "@gaia/shared/onboarding/state/persist";
import Storage from "expo-sqlite/kv-store";
import { createPassedSteps } from "./passed-steps";

const store: OnboardingStore = {
  getItem: (key) => Storage.getItemSync(key),
  setItem: (key, value) => Storage.setItemSync(key, value),
  removeItem: (key) => {
    Storage.removeItemSync(key);
  },
};

/** Each user's half-finished onboarding on this phone. */
export const onboardingProgress = createOnboardingProgress(() => store);
export const passedSteps = createPassedSteps(store);
