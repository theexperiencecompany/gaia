import type { PersistedState } from "./onboarding.types";
import { isKnownNeed } from "./onboardingCopy";

const STORAGE_KEY_PREFIX = "gaia-onboarding-state-v3";
const INTRO_SEEN_PREFIX = "gaia.onboarding.introSeen";

export const loadPersistedState = (
  userId: string,
): Partial<PersistedState> | null => {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(`${STORAGE_KEY_PREFIX}:${userId}`);
    if (raw === null) return null;
    const parsed = JSON.parse(raw) as Partial<PersistedState>;
    const otherNeed = parsed.otherNeed ?? "";
    return {
      responses: parsed.responses ?? {},
      questionIndex: parsed.questionIndex ?? 0,
      selectedNeeds: (parsed.selectedNeeds ?? []).filter(isKnownNeed),
      otherNeed,
      preferencesPersisted: parsed.preferencesPersisted ?? false,
      paidRevealAcked: parsed.paidRevealAcked ?? false,
      platformsConfirmed:
        parsed.platformsConfirmed ?? !!parsed.connectedPlatform,
      connectedPlatform: parsed.connectedPlatform ?? null,
    };
  } catch {
    return null;
  }
};

export const savePersistedState = (
  userId: string,
  state: PersistedState,
): void => {
  if (typeof window === "undefined" || userId === "") return;
  try {
    window.localStorage.setItem(
      `${STORAGE_KEY_PREFIX}:${userId}`,
      JSON.stringify(state),
    );
  } catch {
    // Persistence is best-effort, as in the React wizard.
  }
};

export const clearPersistedState = (userId: string): void => {
  if (typeof window === "undefined" || userId === "") return;
  try {
    window.localStorage.removeItem(`${STORAGE_KEY_PREFIX}:${userId}`);
  } catch {
    // Persistence is best-effort, as in the React wizard.
  }
};

export const loadIntroSeen = (userId: string): boolean => {
  if (typeof window === "undefined" || userId === "") return false;
  try {
    return (
      window.localStorage.getItem(`${INTRO_SEEN_PREFIX}.${userId}`) === "1"
    );
  } catch {
    return false;
  }
};

export const saveIntroSeen = (userId: string): void => {
  if (typeof window === "undefined" || userId === "") return;
  try {
    window.localStorage.setItem(`${INTRO_SEEN_PREFIX}.${userId}`, "1");
  } catch {
    // Persistence is best-effort, as in the React wizard.
  }
};
