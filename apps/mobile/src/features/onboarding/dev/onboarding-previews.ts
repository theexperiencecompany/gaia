import { FIELD_NAMES, questions } from "@gaia/shared/onboarding/questions";
import type { OnboardingState } from "@gaia/shared/onboarding/state/types";
import type { PlanStatus } from "../onboarding-ports";
import type { CueName } from "../rehearsal";

/** How the made-up server behaves. */
export type Answering = "quickly" | "never" | "failing" | "offline";

/** One thing the preview does by itself: when, in seconds after it opens, and what. */
export type Move = readonly [at: number, cue: CueName, value?: string];

export interface OnboardingPreview {
  id: string;
  title: string;
  /** Where the made-up person already is; absent starts from the intro. */
  draft?: Partial<OnboardingState>;
  name?: string;
  saving?: Answering;
  finishing?: Answering;
  plan?: PlanStatus["state"];
  /** This server sells plans in the app. */
  sells?: boolean;
  /** What the plan turns out to be when it is checked again. */
  planOnCheck?: PlanStatus["state"];
  /** The phone may still ask about notifications. */
  canReach?: boolean;
  /** How many times slower than real. The keyboard is the system's and keeps its own pace. */
  slowness?: number;
  isStill?: boolean;
  moves?: readonly Move[];
  /** Drawn in a phone this tall, standing on the bottom of the screen. */
  height?: number;
}

const FOUNDER = { [FIELD_NAMES.PROFESSION]: "founder" };
const Q1: Partial<OnboardingState> = { questionIndex: 0 };
const Q2: Partial<OnboardingState> = { responses: FOUNDER, questionIndex: 1 };
const Q3: Partial<OnboardingState> = {
  responses: FOUNDER,
  questionIndex: 2,
  selectedNeeds: ["inbox", "founder_team_updates"],
};
const ANSWERED: Partial<OnboardingState> = {
  ...Q3,
  responses: { ...FOUNDER, [FIELD_NAMES.HEARD_FROM]: "friend" },
  questionIndex: questions.length,
};
const SAVED: Partial<OnboardingState> = {
  ...ANSWERED,
  preferencesPersisted: true,
};
const picked = (
  ...selectedNeeds: OnboardingState["selectedNeeds"]
): Partial<OnboardingState> => ({ ...Q2, selectedNeeds });

const SHORT = "I keep bees";
const LONG =
  "I run a small bakery and do its books, orders, rota and socials all by myself";
const FOUR_LINES =
  "Answering the same supplier questions every single week, then chasing them all for the replies";
const SE_HEIGHT = 667;

export const ONBOARDING_PREVIEWS: readonly OnboardingPreview[] = [
  { id: "all", title: "The whole way through", planOnCheck: "active" },
  { id: "intro", title: "Intro" },
  { id: "slow-intro", title: "Intro, slow: it all fades out", slowness: 4 },

  { id: "typing", title: "GAIA typing", draft: Q1, slowness: 40 },
  {
    id: "slow-asking",
    title: "Asked, slow: dots become words, answers arrive",
    draft: Q1,
    slowness: 4,
  },
  { id: "q1", title: "Question 1", draft: Q1 },
  { id: "q1-no-name", title: "Question 1, no name", draft: Q1, name: "" },
  { id: "q2", title: "Question 2, nothing chosen", draft: Q2 },
  { id: "q2-one", title: "Question 2, one chosen", draft: picked("inbox") },
  {
    id: "q2-full",
    title: "Question 2, three chosen",
    draft: picked("founder_team_updates", "inbox", "reminders"),
  },
  {
    id: "q2-unchosen",
    title: "Question 2, slow: chosen, then not",
    draft: Q2,
    slowness: 4,
    moves: [
      [3, "pick", "inbox"],
      [7, "pick", "inbox"],
    ],
  },
  { id: "q3", title: "Question 3", draft: Q3 },

  {
    id: "q1-other",
    title: "Question 1, writing, nothing written yet",
    draft: Q1,
    moves: [[3, "write"]],
  },
  {
    id: "q2-other",
    title: "Question 2, writing, one already chosen",
    draft: picked("inbox"),
    moves: [[2, "write"]],
  },
  {
    id: "box-short",
    title: "Writing, a few words",
    draft: Q1,
    moves: [
      [3, "write"],
      [5, "type", SHORT],
    ],
  },
  {
    id: "box-long",
    title: "Writing, several lines",
    draft: picked("inbox"),
    moves: [
      [2, "write"],
      [4, "type", FOUR_LINES],
    ],
  },
  {
    id: "box-limit",
    title: "Writing, at the limit",
    draft: Q1,
    moves: [
      [3, "write"],
      [5, "type", LONG.padEnd(80, "!").slice(0, 80)],
    ],
  },
  {
    id: "box-kept",
    title: "Keyboard put away, words kept",
    draft: Q1,
    moves: [
      [3, "write"],
      [5, "type", SHORT],
      [7, "hideKeyboard"],
    ],
  },
  {
    id: "box-again",
    title: "Keyboard put away, then opened again",
    draft: Q1,
    moves: [
      [3, "write"],
      [5, "type", SHORT],
      [7, "hideKeyboard"],
      [10, "showKeyboard"],
    ],
  },
  {
    id: "box-left",
    title: "Keyboard put away with nothing written",
    draft: Q1,
    moves: [
      [3, "write"],
      [6, "hideKeyboard"],
    ],
  },
  {
    id: "box-sent",
    title: "Written and sent, on to question 2",
    draft: Q1,
    moves: [
      [3, "write"],
      [5, "type", SHORT],
      [7, "send"],
    ],
  },
  {
    id: "box-sent-q2",
    title: "Something else sent, now one of the picks",
    draft: picked("inbox"),
    moves: [
      [2, "write"],
      [4, "type", FOUR_LINES],
      [6, "send"],
    ],
  },

  {
    id: "chosen",
    title: "Chosen, slow: the answer becomes their message",
    draft: Q1,
    slowness: 5,
    moves: [[14, "pick", "engineering"]],
  },
  {
    id: "turned-round",
    title: "Chosen, then back before the move is over",
    draft: Q1,
    moves: [
      [3, "pick", "engineering"],
      [3.2, "back"],
    ],
  },
  {
    id: "continue",
    title: "Continue, slow: three picks sent",
    draft: picked("founder_team_updates", "inbox", "reminders"),
    slowness: 5,
    moves: [[4, "continue"]],
  },
  { id: "back", title: "Back a question", draft: Q3, moves: [[3, "back"]] },
  {
    id: "back-writing",
    title: "Back with the keyboard open",
    draft: picked("inbox"),
    moves: [
      [2, "write"],
      [5, "back"],
    ],
  },
  {
    id: "reading",
    title: "Reading back: the arrow shows",
    draft: Q3,
    moves: [[2, "drag", "0"]],
  },
  {
    id: "reading-return",
    title: "Reading back, then back to the question",
    draft: Q3,
    moves: [
      [2, "drag", "0"],
      [6, "return"],
    ],
  },
  {
    id: "reading-news",
    title: "Reading back while GAIA says something new",
    draft: ANSWERED,
    saving: "offline",
    slowness: 2,
    moves: [[1, "drag", "0"]],
  },

  {
    id: "saving",
    title: "Saving: dots, then words after 4 seconds",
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
    id: "plan-sold",
    title: "Plan step where Pro is sold in the app",
    draft: SAVED,
    sells: true,
    planOnCheck: "none",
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
    id: "reach",
    title: "The last question: notifications",
    draft: SAVED,
    plan: "active",
    canReach: true,
  },
  {
    id: "finish-slow",
    title: "Start chatting, slow server",
    draft: SAVED,
    plan: "active",
    finishing: "never",
  },
  {
    id: "finish-failed",
    title: "Start chatting fails, then works",
    draft: SAVED,
    plan: "active",
    finishing: "offline",
  },

  {
    id: "long-words",
    title: "A long name and long answers of their own",
    name: "Wolfeschlegelsteinhausenbergerdorff Smythe",
    draft: {
      responses: { [FIELD_NAMES.PROFESSION]: LONG },
      questionIndex: 1,
      otherNeed: FOUR_LINES,
      otherNeedOpen: true,
    },
  },
  { id: "se-q1", title: "iPhone SE: question 1", draft: Q1, height: SE_HEIGHT },
  { id: "se-q2", title: "iPhone SE: question 2", draft: Q2, height: SE_HEIGHT },
  { id: "se-q3", title: "iPhone SE: question 3", draft: Q3, height: SE_HEIGHT },
  {
    id: "se-other",
    title: "iPhone SE: writing",
    draft: picked("inbox"),
    height: SE_HEIGHT,
    moves: [[2, "write"]],
  },
  {
    id: "se-plan",
    title: "iPhone SE: no plan yet",
    draft: SAVED,
    height: SE_HEIGHT,
  },
  {
    id: "still-q1",
    title: "Reduced motion: question 1",
    draft: Q1,
    isStill: true,
  },
  {
    id: "still-chosen",
    title: "Reduced motion: chosen",
    draft: Q1,
    isStill: true,
    moves: [[3, "pick", "engineering"]],
  },
];
