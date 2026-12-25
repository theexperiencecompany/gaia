import type { OnboardingStore } from "@gaia/shared/onboarding/state/persist";
import { PHONE_STEPS, type PhoneStep } from "./steps";

const key = (userId: string) => `gaia.onboarding.passed.${userId}`;

export interface PassedSteps {
  load: (userId: string) => PhoneStep[];
  save: (userId: string, passed: readonly PhoneStep[]) => void;
  clear: (userId: string) => void;
}

/** Which of the phone's own steps someone is past, kept when the app closes. */
export const createPassedSteps = (store: OnboardingStore): PassedSteps => ({
  load: (userId) => {
    const kept = store.getItem(key(userId))?.split(" ") ?? [];
    // Gmail used to come before the wardrobe, where the server refused everyone who had not paid yet.
    const isOldInbox = !kept
      .slice(0, kept.indexOf("inbox"))
      .includes("customise");
    return PHONE_STEPS.filter(
      (step) => kept.includes(step) && !(step === "inbox" && isOldInbox),
    );
  },
  save: (userId, passed) => store.setItem(key(userId), passed.join(" ")),
  clear: (userId) => store.removeItem(key(userId)),
});
