import { isKnownNeed, questions } from "../questions";
import type { OnboardingState } from "./types";

// v3 = the paid-first flow. A bumped key stops a half-finished v2 run from
// rehydrating into a shape that no longer has those stages. The user id is
// part of the key, so a second account on the same device starts from question one.
const STORAGE_KEY_PREFIX = "gaia-onboarding-state-v3";

const storageKey = (userId: string) => `${STORAGE_KEY_PREFIX}:${userId}`;

// The intro is remembered per user under its own key: it survives the wizard
// blob's version bumps (an intro already watched should not replay because
// the state shape changed) and is written at a different moment.
const INTRO_SEEN_PREFIX = "gaia.onboarding.introSeen";

const introSeenKey = (userId: string) =>
  userId ? `${INTRO_SEEN_PREFIX}.${userId}` : null;

interface PersistedShape {
  responses: Record<string, string>;
  questionIndex: number;
  selectedNeeds: string[];
  otherNeed: string;
  preferencesPersisted: boolean;
  mascotChosen: boolean;
  paidRevealAcked: boolean;
  platformsConfirmed: boolean;
  connectedPlatform: string | null;
}

/** The device's own key-value store, such as the browser's localStorage. */
export interface OnboardingStore {
  getItem: (key: string) => string | null;
  setItem: (key: string, value: string) => void;
  removeItem: (key: string) => void;
}

export interface OnboardingProgress {
  loadPersisted: (userId: string) => Partial<OnboardingState> | null;
  savePersisted: (userId: string, state: OnboardingState) => void;
  clearPersisted: (userId: string) => void;
  loadIntroSeen: (userId: string) => boolean;
  saveIntroSeen: (userId: string) => void;
  clearIntroSeen: (userId: string) => void;
}

function pick(state: OnboardingState): PersistedShape {
  return {
    responses: state.responses,
    questionIndex: state.questionIndex,
    selectedNeeds: state.selectedNeeds,
    otherNeed: state.otherNeed,
    preferencesPersisted: state.preferencesPersisted,
    mascotChosen: state.mascotChosen,
    paidRevealAcked: state.paidRevealAcked,
    platformsConfirmed: state.platformsConfirmed,
    connectedPlatform: state.connectedPlatform,
  };
}

function restore(raw: string): Partial<OnboardingState> {
  const parsed = JSON.parse(raw) as Partial<PersistedShape>;
  return {
    responses: parsed.responses ?? {},
    // Answers already stored on the server close the questions, even when a
    // later build added one: the run is past them and will not save again.
    questionIndex: parsed.preferencesPersisted
      ? questions.length
      : (parsed.questionIndex ?? 0),
    // A chip set from an older build must not resurrect a value the API
    // no longer accepts.
    selectedNeeds: (parsed.selectedNeeds ?? []).filter(isKnownNeed),
    otherNeed: parsed.otherNeed ?? "",
    // The open flag is derived, not stored: words in the cache mean the
    // field was open when they were typed.
    otherNeedOpen: (parsed.otherNeed ?? "") !== "",
    preferencesPersisted: parsed.preferencesPersisted ?? false,
    // A run from before this step existed is not sent back to it.
    mascotChosen: parsed.mascotChosen ?? parsed.preferencesPersisted ?? false,
    paidRevealAcked: parsed.paidRevealAcked ?? false,
    platformsConfirmed: parsed.platformsConfirmed ?? !!parsed.connectedPlatform,
    connectedPlatform: parsed.connectedPlatform ?? null,
  };
}

/**
 * The wizard's saved progress on this device. openStore answers null where
 * there is no device (a server render); a store that refuses (private mode,
 * quota) loses the progress, never the wizard.
 */
export function createOnboardingProgress(
  openStore: () => OnboardingStore | null,
): OnboardingProgress {
  const attempt = <T>(use: (store: OnboardingStore) => T, otherwise: T): T => {
    try {
      const store = openStore();
      return store ? use(store) : otherwise;
    } catch {
      return otherwise;
    }
  };

  return {
    loadPersisted: (userId) =>
      attempt((store) => {
        const raw = store.getItem(storageKey(userId));
        return raw ? restore(raw) : null;
      }, null),
    savePersisted: (userId, state) =>
      attempt(
        (store) =>
          store.setItem(storageKey(userId), JSON.stringify(pick(state))),
        undefined,
      ),
    clearPersisted: (userId) =>
      attempt((store) => store.removeItem(storageKey(userId)), undefined),
    loadIntroSeen: (userId) => {
      const key = introSeenKey(userId);
      return key
        ? attempt((store) => store.getItem(key) === "1", false)
        : false;
    },
    saveIntroSeen: (userId) => {
      const key = introSeenKey(userId);
      if (key) attempt((store) => store.setItem(key, "1"), undefined);
    },
    clearIntroSeen: (userId) => {
      const key = introSeenKey(userId);
      if (key) attempt((store) => store.removeItem(key), undefined);
    },
  };
}
