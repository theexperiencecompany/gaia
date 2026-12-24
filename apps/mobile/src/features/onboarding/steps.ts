import type { OnboardingStore } from "@gaia/shared/onboarding/state/persist";

/** The order of onboarding on the phone. Moving a step is moving its line here. */
export const ORDER = [
  "hello",
  "job",
  "needs",
  "source",
  "inbox",
  "customise",
  "plan",
  "reach",
] as const;

type OrderedStep = (typeof ORDER)[number];
/** After the last one, the first chat is being set up. */
export type Step = OrderedStep | "chat";

/** The questions, by their place in the shared list. */
const QUESTION_INDEX: Partial<Record<Step, number>> = {
  job: 0,
  needs: 1,
  source: 2,
};
/** Steps only the phone has: it remembers itself that they are done. */
const PHONE_STEPS = ["inbox", "customise", "reach"] as const;
export type PhoneStep = (typeof PHONE_STEPS)[number];

export interface Standing {
  hasMet: boolean;
  questionIndex: number;
  /** The server has the answers. */
  isSaved: boolean;
  isPaid: boolean;
  passed: readonly PhoneStep[];
}

function isBehind(step: OrderedStep, standing: Standing): boolean {
  const question = QUESTION_INDEX[step];
  if (question !== undefined) return standing.questionIndex > question;
  if (step === "hello") return standing.hasMet || standing.questionIndex > 0;
  // The first chat is written from the answers, so nobody passes the plan before they are saved.
  if (step === "plan") return standing.isSaved && standing.isPaid;
  return standing.passed.some((passed) => passed === step);
}

/** The first step that is not behind them. */
export const stepAt = (standing: Standing): Step =>
  ORDER.find((step) => !isBehind(step, standing)) ?? "chat";

/** Hello is not a step of the way. */
export const PROGRESS_STEPS = ORDER.length - 1;
export const progressAt = (step: Step): number =>
  step === "chat" ? PROGRESS_STEPS : ORDER.indexOf(step);

/** The step this one goes back to; undefined where there is no way back. */
export function stepBefore(step: Step): Step | undefined {
  // Once the last question is answered its save is on its way.
  if (step === "hello" || step === "job" || step === "inbox") return undefined;
  // Paid for, or finished: there is nothing to undo.
  if (step === "reach" || step === "chat") return undefined;
  return ORDER[ORDER.indexOf(step) - 1];
}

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
    return PHONE_STEPS.filter((step) => kept.includes(step));
  },
  save: (userId, passed) => store.setItem(key(userId), passed.join(" ")),
  clear: (userId) => store.removeItem(key(userId)),
});
