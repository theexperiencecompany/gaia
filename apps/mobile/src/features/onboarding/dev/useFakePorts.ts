import { ApiError } from "@gaia/shared/api/apiError";
import type { OnboardingResponse } from "@gaia/shared/api/generated";
import {
  createOnboardingProgress,
  type OnboardingStore,
} from "@gaia/shared/onboarding/state/persist";
import { useState } from "react";
import { Alert } from "react-native";
import type { OnboardingPorts, PlanStatus } from "../onboarding-ports";
import { createPassedSteps } from "../steps";
import type { Answering, OnboardingPreview } from "./onboarding-previews";

const QUICK_MS = 700;
/** GAIA celebrates before the next step comes. */
const PAID_MS = 1300;

const wait = (ms: number) =>
  new Promise<void>((resolve) => setTimeout(resolve, ms));

/** A made-up server call; one that fails does so until the person tries again. */
function fakeCall<T>(
  answering: Answering,
  result: T,
  /** How often the flow asks before it tells the person. */
  triesBeforeSaying: number,
): () => Promise<T> {
  let hasRefused = false;
  let offlineTries = triesBeforeSaying;
  return async () => {
    if (answering === "never") return new Promise<T>(() => undefined);
    await wait(QUICK_MS);
    if (answering === "failing" && !hasRefused) {
      hasRefused = true;
      throw new ApiError("Not accepted", 422);
    }
    if (answering === "offline" && offlineTries > 0) {
      offlineTries -= 1;
      throw new ApiError("Could not reach GAIA.", 0);
    }
    return result;
  };
}

const FINISHED: OnboardingResponse = {
  success: true,
  message: "",
  user: {
    user_id: "preview",
    onboarding: {
      completed: true,
      completed_at: null,
      phase: null,
      preferences: {},
      first_message_conversation_id: null,
    },
  },
};

const report = () => Promise.resolve();

/** Onboarding's whole outside world, made up for one preview and gone with it. */
export function useFakePorts(
  preview: OnboardingPreview,
  onLeave: () => void,
): OnboardingPorts {
  const { draft = null, name = "Ada Lovelace" } = preview;
  const id = `preview-${preview.id}`;
  const [world] = useState(() => {
    const kept = new Map<string, string>();
    const store: OnboardingStore = {
      getItem: (key) => kept.get(key) ?? null,
      setItem: (key, value) => void kept.set(key, value),
      removeItem: (key) => void kept.delete(key),
    };
    const progress = createOnboardingProgress(() => store);
    const passedSteps = createPassedSteps(store);
    if (preview.draft) progress.saveIntroSeen(id);
    passedSteps.save(id, preview.passed ?? []);
    return {
      progress,
      passedSteps,
      save: fakeCall(preview.saving ?? "quickly", undefined, 3),
      complete: fakeCall(preview.finishing ?? "quickly", FINISHED, 1),
    };
  });
  const [planState, setPlanState] = useState<PlanStatus["state"]>(
    preview.plan ?? "none",
  );
  const [hasInbox, setHasInbox] = useState(preview.hasInbox ?? false);
  const check = async () => {
    await wait(QUICK_MS * 2);
    if (preview.planOnCheck) setPlanState(preview.planOnCheck);
  };
  const say = (what: string) =>
    Alert.alert("Preview", what, [{ text: "OK", onPress: onLeave }]);

  return {
    user: {
      id,
      email: "ada@example.com",
      name: name || "ada",
    },
    firstName: name.split(" ")[0] || undefined,
    mascot: undefined,
    saveMascot: async () => undefined,
    serverDraft: draft,
    ...world,
    onSaved: () => undefined,
    report,
    inbox: {
      isConnected: hasInbox,
      connect: async () => {
        await wait(QUICK_MS * 2);
        if (preview.inboxFails) return "failed";
        setHasInbox(true);
        return "connected";
      },
    },
    plan: { state: planState, check },
    planStore: preview.hasStore
      ? {
          offers: [
            { length: "monthly", price: "$33.99" },
            {
              length: "yearly",
              price: "$339.99",
              perMonth: "$28.33",
              saving: "2 months free",
            },
          ],
          buy: async () => {
            await wait(QUICK_MS);
            if (preview.buyingFails) return "failed";
            setTimeout(() => setPlanState("active"), PAID_MS);
            return "bought";
          },
          restore: async () => {
            await wait(QUICK_MS);
            return "nothing";
          },
        }
      : undefined,
    reach: {
      canAsk: async () => preview.canReach ?? false,
      accept: () => wait(QUICK_MS),
      decline: async () => undefined,
    },
    onFinished: () => say("The first chat opens here."),
    onSignOut: () => say("This signs out and shows the sign-in screen."),
    onContactSupport: () => say("Help and feedback opens here."),
  };
}
