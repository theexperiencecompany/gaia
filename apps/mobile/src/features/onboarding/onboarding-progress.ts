import { createOnboardingProgress } from "@gaia/shared/onboarding/state/persist";
import Storage from "expo-sqlite/kv-store";

/** Each user's half-finished onboarding on this phone. */
export const onboardingProgress = createOnboardingProgress(() => ({
  getItem: (key) => Storage.getItemSync(key),
  setItem: (key, value) => Storage.setItemSync(key, value),
  removeItem: (key) => {
    Storage.removeItemSync(key);
  },
}));
