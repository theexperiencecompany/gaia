import type { PurchasePhase } from "@gaia/shared/billing";
import { FIELD_NAMES, questions } from "@gaia/shared/onboarding/questions";
import type { OnboardingState } from "@gaia/shared/onboarding/state/types";
import type { PlanStore } from "@/features/billing/offers";
import type { PlanStatus } from "../onboarding-ports.types";
import type { CueName } from "../rehearsal";
import type { PhoneStep } from "../steps";

/** How the made-up server behaves. */
export type Answering = "quickly" | "never" | "failing" | "offline";

/** One thing the preview does by itself: when, in seconds after it opens, and what. */
export type Move = readonly [at: number, cue: CueName, value?: string];

export interface OnboardingPreview {
  id: string;
  title: string;
  /** Where the made-up person already is; absent starts from hello. */
  draft?: Partial<OnboardingState>;
  passed?: readonly PhoneStep[];
  name?: string;
  saving?: Answering;
  finishing?: Answering;
  hasInbox?: boolean;
  /** How connecting Gmail ends when it does not work. */
  connecting?: "failed" | "dismissed";
  plan?: PlanStatus["state"];
  /** What the plan turns out to be when it is checked again. */
  planOnCheck?: PlanStatus["state"];
  /** Plans can be bought, at made-up prices, and how the store answers. */
  shop?: Exclude<PlanStore["status"], "not-sold">;
  /** Where buying ends; paid unless it says otherwise. */
  buying?: PurchasePhase;
  /** The phone may still ask about notifications. */
  canReach?: boolean;
  /** How many times slower than real. The keyboard is the system's and keeps its own pace. */
  slowness?: number;
  isStill?: boolean;
  /** Opens with the wardrobe already open. */
  isDressing?: boolean;
  moves?: readonly Move[];
  /** Drawn in a phone this tall, standing on the bottom of the screen. */
  height?: number;
}

const FOUNDER = { [FIELD_NAMES.PROFESSION]: "founder" };
const JOB: Partial<OnboardingState> = { questionIndex: 0 };
const NEEDS: Partial<OnboardingState> = {
  responses: FOUNDER,
  questionIndex: 1,
};
const SOURCE: Partial<OnboardingState> = {
  responses: FOUNDER,
  questionIndex: 2,
  selectedNeeds: ["inbox", "founder_team_updates"],
};
const ANSWERED: Partial<OnboardingState> = {
  ...SOURCE,
  responses: { ...FOUNDER, [FIELD_NAMES.HEARD_FROM]: "friend" },
  questionIndex: questions.length,
};
const SAVED: Partial<OnboardingState> = {
  ...ANSWERED,
  preferencesPersisted: true,
};
const picked = (
  ...selectedNeeds: OnboardingState["selectedNeeds"]
): Partial<OnboardingState> => ({ ...NEEDS, selectedNeeds });
const DRESSED: readonly PhoneStep[] = ["customise"];
const PAST_INBOX: readonly PhoneStep[] = ["customise", "inbox"];
/** Paid for, and on to Gmail. */
const HIRED = { draft: SAVED, passed: DRESSED, plan: "active" } as const;

const LONG =
  "I run a small bakery and do its books, orders, rota and socials all by myself";
const FOUR_LINES =
  "Answering the same supplier questions every single week, then chasing them all for the replies";
const SE_HEIGHT = 667;

export const ONBOARDING_PREVIEWS: readonly OnboardingPreview[] = [
  {
    id: "all",
    title: "The whole way through",
    canReach: true,
    shop: "ready",
  },
  { id: "hello", title: "Hello" },
  { id: "job", title: "What do you do?", draft: JOB },
  { id: "needs", title: "What's on your plate?", draft: NEEDS },
  { id: "source", title: "How did you find me?", draft: SOURCE },
  {
    id: "customise",
    title: "Customise me",
    draft: SAVED,
  },
  {
    id: "wardrobe",
    title: "The wardrobe",
    draft: SAVED,
    isDressing: true,
  },
  {
    id: "plan",
    title: "The plans",
    draft: SAVED,
    passed: DRESSED,
    shop: "ready",
    canReach: true,
  },
  {
    id: "plan-fails",
    title: "The plans, buying fails",
    draft: SAVED,
    passed: DRESSED,
    shop: "ready",
    buying: { name: "failed", reason: "store" },
  },
  {
    id: "plan-waiting",
    title: "The plans, a parent must approve",
    draft: SAVED,
    passed: DRESSED,
    shop: "ready",
    buying: { name: "waiting" },
  },
  {
    id: "plan-prices",
    title: "The plans, prices still loading",
    draft: SAVED,
    passed: DRESSED,
    shop: "loading",
  },
  {
    id: "plan-unreachable",
    title: "The plans can't be loaded, then Try again works",
    draft: SAVED,
    passed: DRESSED,
    shop: "unreachable",
  },
  {
    id: "plan-elsewhere",
    title: "No plan, and none sold here",
    draft: SAVED,
    passed: DRESSED,
  },
  { id: "inbox", title: "First, your inbox", ...HIRED, canReach: true },
  {
    id: "reach",
    title: "Notifications",
    draft: SAVED,
    passed: PAST_INBOX,
    plan: "active",
    canReach: true,
  },
  {
    id: "chat",
    title: "Setting up the first chat, slow server",
    draft: SAVED,
    passed: PAST_INBOX,
    plan: "active",
    finishing: "never",
  },

  { id: "hello-no-name", title: "Hello, no name", name: "" },
  {
    id: "needs-full",
    title: "Your plate, three picked",
    draft: picked("founder_team_updates", "inbox", "reminders"),
  },
  {
    id: "job-writing",
    title: "What do you do, in their words",
    draft: JOB,
    moves: [[1, "write"]],
  },
  {
    id: "needs-writing",
    title: "Your plate, in their words, one already picked",
    draft: picked("inbox"),
    moves: [
      [1, "write"],
      [2, "type", FOUR_LINES],
    ],
  },
  {
    id: "inbox-connected",
    title: "Your inbox, already connected",
    ...HIRED,
    hasInbox: true,
  },
  {
    id: "inbox-failed",
    title: "Your inbox, connecting fails",
    ...HIRED,
    connecting: "failed",
  },
  {
    id: "inbox-closed",
    title: "Your inbox, Google's page is closed",
    ...HIRED,
    connecting: "dismissed",
  },
  {
    id: "save-failed",
    title: "Saving refused, then Try again works",
    draft: ANSWERED,
    passed: DRESSED,
    saving: "failing",
  },
  {
    id: "plan-loading",
    title: "Checking the plan, slow server",
    draft: SAVED,
    passed: DRESSED,
    plan: "loading",
  },
  {
    id: "plan-failed",
    title: "Checking the plan failed or offline",
    draft: SAVED,
    passed: DRESSED,
    plan: "failed",
    planOnCheck: "none",
  },
  {
    id: "chat-failed",
    title: "The first chat fails, then works",
    draft: SAVED,
    passed: PAST_INBOX,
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
  {
    id: "long-name",
    title: "Hello to a long name",
    name: "Wolfeschlegelsteinhausenbergerdorff Smythe",
  },
  {
    id: "se-job",
    title: "iPhone SE: what do you do?",
    draft: JOB,
    height: SE_HEIGHT,
  },
  {
    id: "se-needs",
    title: "iPhone SE: your plate",
    draft: NEEDS,
    height: SE_HEIGHT,
  },
  {
    id: "se-source",
    title: "iPhone SE: how did you find me?",
    draft: SOURCE,
    height: SE_HEIGHT,
  },
  {
    id: "se-plan",
    title: "iPhone SE: the plans",
    draft: SAVED,
    passed: DRESSED,
    shop: "ready",
    canReach: true,
    height: SE_HEIGHT,
  },
  { id: "still", title: "Reduced motion", isStill: true },
  { id: "slow", title: "Everything four times slower", slowness: 4 },
];
