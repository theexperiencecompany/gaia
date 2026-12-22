/**
 * The answers a visitor gave on the public /demo page, carried across sign-up
 * into a new account's onboarding so it does not ask them again. Written by
 * the demo, read once by the onboarding hydrate, cleared once the wizard has
 * stored its own copy. Everything read back is validated: storage is user
 * controlled and may predate the current option lists.
 */

import type { HeardFrom } from "@shared/api/generated";
import {
  FIELD_NAMES,
  isHeardFrom,
  isListedProfession,
  NEEDS_MAX_SELECTION,
  needOptionsFor,
  type OnboardingNeed,
  questions,
} from "../constants";
import {
  isPreviewPlatform,
  type PlatformPreviewPlatform,
} from "../constants/platformPreviewMessages";
import type { OnboardingState } from "./types";

const DEMO_ANSWERS_KEY = "gaia.demo.answers.v1";

export interface DemoAnswers {
  profession: string;
  needs: OnboardingNeed[];
  platform: PlatformPreviewPlatform;
  heardFrom: HeardFrom | null;
}

export function saveDemoAnswers(answers: DemoAnswers): void {
  try {
    localStorage.setItem(DEMO_ANSWERS_KEY, JSON.stringify(answers));
  } catch {
    // localStorage unavailable (private mode, quota): onboarding asks from Q1.
  }
}

export function clearDemoAnswers(): void {
  try {
    localStorage.removeItem(DEMO_ANSWERS_KEY);
  } catch {
    // localStorage unavailable (private mode, quota, etc.) — best-effort.
  }
}

function readDemoAnswers(): Partial<Record<keyof DemoAnswers, unknown>> | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = localStorage.getItem(DEMO_ANSWERS_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : null;
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

const questionIndexOf = (fieldName: string) =>
  questions.findIndex((q) => q.fieldName === fieldName);

/**
 * The demo's answers as a wizard draft, resumed at the first question they
 * did not answer. A typed-in job ("other") is not carried: Q1 needs their own
 * words, so the draft starts there with Q2's picks waiting.
 */
export function demoDraft(): Partial<OnboardingState> | null {
  const stored = readDemoAnswers();
  if (!stored) return null;

  const profession =
    typeof stored.profession === "string" &&
    isListedProfession(stored.profession)
      ? stored.profession
      : null;
  // A role pain only counts for its own role: the API rejects it otherwise.
  const allowed = needOptionsFor(profession).map((option) => option.value);
  const needs = (Array.isArray(stored.needs) ? stored.needs : [])
    .filter(
      (need): need is OnboardingNeed =>
        typeof need === "string" &&
        (allowed as readonly string[]).includes(need),
    )
    .slice(0, NEEDS_MAX_SELECTION);
  const heardFrom =
    typeof stored.heardFrom === "string" && isHeardFrom(stored.heardFrom)
      ? stored.heardFrom
      : null;
  const preferredPlatform =
    typeof stored.platform === "string" && isPreviewPlatform(stored.platform)
      ? stored.platform
      : null;

  if (!profession && needs.length === 0) return null;

  const questionIndex = !profession
    ? questionIndexOf(FIELD_NAMES.PROFESSION)
    : needs.length === 0
      ? questionIndexOf(FIELD_NAMES.NEEDS)
      : heardFrom
        ? questions.length
        : questionIndexOf(FIELD_NAMES.HEARD_FROM);

  return {
    responses: {
      ...(profession ? { [FIELD_NAMES.PROFESSION]: profession } : {}),
      ...(heardFrom ? { [FIELD_NAMES.HEARD_FROM]: heardFrom } : {}),
    },
    questionIndex,
    selectedNeeds: needs,
    preferredPlatform,
  };
}
