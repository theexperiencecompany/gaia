import type { MascotLook } from "@gaia/shared/mascot/options";
import type { OptionValue } from "@gaia/shared/onboarding/options.types";
import type { MascotReaction } from "@/features/mascot/lib/actor";

/** What GAIA puts on for each job, until the next question. */
const FOR_WORK: Partial<Record<OptionValue, Partial<MascotLook>>> = {
  founder: { headwear: "crown" },
  executive: { neckwear: "bow-tie" },
  sales: { eyewear: "aviators" },
  product: { eyewear: "wire-rounds" },
  creative: { headwear: "beret" },
  engineering: { earwear: "studio-headphones" },
  marketing: { eyewear: "heart-shades" },
  finance: { eyewear: "monocle" },
  student: { headwear: "grad-cap" },
};
/** For a job in their own words. */
const FOR_ANY_WORK: Partial<MascotLook> = { headwear: "party-hat" };

export const dressedForWork = (
  look: MascotLook,
  job: string | null,
): MascotLook =>
  job ? { ...look, ...(FOR_WORK[job as OptionValue] ?? FOR_ANY_WORK) } : look;

const today = () => {
  const now = new Date();
  return {
    day: now.getDate(),
    month: now
      .toLocaleString("en-US", { month: "short" })
      .toUpperCase()
      .slice(0, 3),
  };
};

const NEED_MS = 1700;
/** What GAIA acts out for something it takes over; the pairs for one job act as the nearest of these. */
const FOR_NEED: Partial<Record<OptionValue, MascotReaction["state"]>> = {
  inbox: "email",
  calendar: "scheduling",
  mornings: "morningBrief",
  reminders: "reminding",
  grunt_work: "automating",
  tools: "connecting",
  something_else: "listening",
  founder_team_updates: "chatting",
  founder_competitors: "searching",
  executive_reports: "reading",
  executive_decisions: "checklist",
  sales_leads: "chatting",
  sales_call_research: "searching",
  product_feedback: "reading",
  product_specs: "writing",
  marketing_content: "posting",
  marketing_reports: "analysing",
  engineering_prs: "coding",
  engineering_notifications: "reminding",
  finance_numbers: "chatting",
  finance_reports: "analysing",
  creative_revisions: "creating",
  creative_deadlines: "scheduling",
  student_assignments: "checklist",
  student_exams: "learning",
};

const FOR_SOURCE: Partial<Record<OptionValue, string>> = {
  friend: "adoring",
  youtube: "excited",
  ai_assistant: "smug",
  google: "proud",
};

/** GAIA's answer to everything a person does here. It is never sad about a no. */
export const REACTIONS = {
  met: { mood: "beam", ms: 420 },
  job: { mood: "delighted", ms: 900 },
  needPicked: (need: string): MascotReaction => {
    const state = FOR_NEED[need as OptionValue] ?? "listening";
    return {
      state,
      date: state === "scheduling" ? today() : undefined,
      ms: NEED_MS,
    };
  },
  needDropped: { mood: "curious", ms: 500 },
  needRefused: { mood: "skeptical", ms: 900 },
  needsSent: { mood: "determined", ms: 420 },
  source: (source: string): MascotReaction => ({
    mood: FOR_SOURCE[source as OptionValue] ?? "wink",
    ms: 800,
  }),
  writing: { state: "listening", ms: 1200 },
  later: { mood: "wink", ms: 500 },
  /** It likes how it is, and how it turned out. */
  keptAsIs: { mood: "beam", ms: 700 },
  kept: { state: "done", ms: 1400 },
  /** As pleased with a month as with a year. */
  yearPicked: { mood: "excited", ms: 800 },
  monthPicked: { mood: "happy", ms: 800 },
  paid: { state: "celebrating", ms: 1300 },
  /** Rings its bell, and is pleased. */
  notified: [
    { state: "reminding", ms: 700 },
    { mood: "happy", ms: 400 },
  ],
} as const satisfies Record<
  string,
  | MascotReaction
  | readonly MascotReaction[]
  | ((answer: string) => MascotReaction)
>;
