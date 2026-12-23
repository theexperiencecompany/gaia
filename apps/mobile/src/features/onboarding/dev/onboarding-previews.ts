import { FIELD_NAMES, questions } from "@gaia/shared/onboarding/questions";
import type { OnboardingState } from "@gaia/shared/onboarding/state/types";
import type { PlanStatus } from "../onboarding-ports";

/** How the made-up server behaves. */
export type Answering = "quickly" | "never" | "failing" | "offline";

export interface OnboardingPreview {
  id: string;
  title: string;
  /** Where the made-up person already is; absent starts from the intro. */
  draft?: Partial<OnboardingState>;
  name?: string;
  saving?: Answering;
  finishing?: Answering;
  plan?: PlanStatus["state"];
  /** How many times slower than real, for a moment a still picture misses. */
  slowness?: number;
  /** An answer that picks itself after two seconds. */
  pick?: string;
  hasPicture?: boolean;
  /** What the plan turns out to be when it is checked again. */
  planOnCheck?: PlanStatus["state"];
}

const FOUNDER = { [FIELD_NAMES.PROFESSION]: "founder" };
const ANSWERED: Partial<OnboardingState> = {
  responses: { ...FOUNDER, [FIELD_NAMES.HEARD_FROM]: "friend" },
  questionIndex: questions.length,
  selectedNeeds: ["inbox", "founder_team_updates"],
};
const SAVED: Partial<OnboardingState> = {
  ...ANSWERED,
  preferencesPersisted: true,
};

export const ONBOARDING_PREVIEWS: readonly OnboardingPreview[] = [
  { id: "all", title: "The whole way through", planOnCheck: "active" },
  { id: "intro", title: "Intro" },
  { id: "q1", title: "Question 1", draft: { questionIndex: 0 } },
  {
    id: "q1-no-name",
    title: "Question 1, no name on the account",
    draft: { questionIndex: 0 },
    name: "",
  },
  {
    id: "q1-other",
    title: "Question 1, typing their own job",
    draft: { questionIndex: 0, draftChoice: "other" },
  },
  {
    id: "q2",
    title: "Question 2",
    draft: { responses: FOUNDER, questionIndex: 1 },
  },
  {
    id: "q2-full",
    title: "Question 2, three picked",
    draft: {
      responses: FOUNDER,
      questionIndex: 1,
      selectedNeeds: ["founder_team_updates", "inbox", "reminders"],
    },
  },
  {
    id: "q2-other",
    title: "Question 2, typing something else",
    draft: {
      responses: FOUNDER,
      questionIndex: 1,
      selectedNeeds: ["inbox"],
      otherNeedOpen: true,
    },
  },
  {
    id: "q3",
    title: "Question 3",
    draft: { ...ANSWERED, responses: FOUNDER, questionIndex: 2 },
  },
  {
    id: "saving",
    title: "Saving, slow server",
    draft: ANSWERED,
    saving: "never",
  },
  {
    id: "save-failed",
    title: "Saving refused, then Try again works",
    draft: ANSWERED,
    saving: "failing",
  },
  {
    id: "save-offline",
    title: "Saving offline: tries for a few seconds first",
    draft: ANSWERED,
    saving: "offline",
  },
  {
    id: "plan-loading",
    title: "Checking the plan, slow server",
    draft: SAVED,
    plan: "loading",
  },
  {
    id: "plan-failed",
    title: "Checking the plan failed or offline",
    draft: SAVED,
    plan: "failed",
    planOnCheck: "none",
  },
  { id: "plan", title: "No plan yet", draft: SAVED, planOnCheck: "none" },
  {
    id: "plan-arrives",
    title: "No plan, then Check again finds one",
    draft: SAVED,
    planOnCheck: "active",
  },
  { id: "finish", title: "Start chatting", draft: SAVED, plan: "active" },
  {
    id: "finish-slow",
    title: "Start chatting, slow server",
    draft: SAVED,
    plan: "active",
    finishing: "never",
  },
  {
    id: "finish-failed",
    title: "Start chatting fails or offline, then works",
    draft: SAVED,
    plan: "active",
    finishing: "offline",
  },
  {
    id: "long-words",
    title: "A long name, and a long job in their own words",
    name: "Wolfeschlegelsteinhausenbergerdorff Smythe",
    draft: {
      responses: {
        [FIELD_NAMES.PROFESSION]:
          "I run a small bakery and do its books, orders and socials all by myself",
      },
      questionIndex: 1,
      otherNeed: "Answering the same supplier questions every single week",
      otherNeedOpen: true,
    },
  },
  {
    id: "picture",
    title: "Someone with a profile picture",
    draft: { questionIndex: 0 },
    hasPicture: true,
  },
  {
    id: "slow-intro",
    title: "Slow: the mark settles into the header",
    slowness: 5,
  },
  {
    id: "slow-dots",
    title: "Slow: the dots become words, then the answers arrive",
    draft: { questionIndex: 0 },
    slowness: 5,
  },
  {
    id: "slow-choose",
    title: "Slow: a chosen answer becomes their message",
    draft: { questionIndex: 0 },
    slowness: 6,
    pick: "engineering",
  },
  {
    id: "slow-continue",
    title: "Slow: Continue sends three picks",
    draft: {
      responses: FOUNDER,
      questionIndex: 1,
      selectedNeeds: ["founder_team_updates", "inbox", "reminders"],
    },
    slowness: 6,
    pick: "submit",
  },
  {
    id: "slow-save-failed",
    title: "Slow: waiting dots, words, then the failure",
    draft: ANSWERED,
    saving: "offline",
    slowness: 3,
  },
];
