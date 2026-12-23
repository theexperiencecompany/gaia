import { ApiError } from "@gaia/shared/api/apiError";
import type { OnboardingResponse } from "@gaia/shared/api/generated";
import { createOnboardingProgress } from "@gaia/shared/onboarding/state/persist";
import { useState } from "react";
import { Alert, Image } from "react-native";
import type { OnboardingPorts, PlanStatus } from "../onboarding-ports";
import type { Answering, OnboardingPreview } from "./onboarding-previews";

const QUICK_MS = 700;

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

const SOME_PICTURE = Image.resolveAssetSource(
  require("@/assets/icons/gaialogo.png"),
).uri;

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
    const progress = createOnboardingProgress(() => ({
      getItem: (key) => kept.get(key) ?? null,
      setItem: (key, value) => void kept.set(key, value),
      removeItem: (key) => void kept.delete(key),
    }));
    if (preview.draft) progress.saveIntroSeen(id);
    return {
      progress,
      save: fakeCall(preview.saving ?? "quickly", undefined, 3),
      complete: fakeCall(preview.finishing ?? "quickly", FINISHED, 1),
    };
  });
  const [planState, setPlanState] = useState<PlanStatus["state"]>(
    preview.plan ?? "none",
  );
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
      picture: preview.hasPicture ? SOME_PICTURE : null,
    },
    firstName: name.split(" ")[0] || undefined,
    serverDraft: draft,
    ...world,
    onSaved: () => undefined,
    report,
    plan: { state: planState, check },
    onFinished: () => say("The first chat opens here."),
    onSignOut: () => say("This signs out and shows the sign-in screen."),
    onContactSupport: () => say("Help and feedback opens here."),
  };
}
