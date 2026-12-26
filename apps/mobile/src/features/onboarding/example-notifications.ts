import type { OnboardingNeed } from "@gaia/shared/onboarding/questions";
import { OTHER_NEED } from "@gaia/shared/onboarding/questions";

/**
 * What GAIA could send on a normal day, by what someone wants off their plate. Made up: they
 * show what a notification is for, and never say anything about the person.
 */
const EXAMPLES = {
  inbox: "Sam replied. Yes needed by 5.",
  reminders: "Rent is due tomorrow. Want a nudge at 6?",
  calendar: "Design review in 15 minutes. Your notes are ready.",
  mornings: "Your brief is ready. 3 emails, 1 meeting, rain at 5.",
  grunt_work: "The weekly report is done. Read it before I send it?",
  tools: "I moved the Slack notes into Notion.",
  [OTHER_NEED]: "Found 4 that fit. The cheapest is $12 a month.",
} as const;

type Example = keyof typeof EXAMPLES;

/** Shown after their own, so there are always enough to stack. */
const ALWAYS: readonly Example[] = [
  "inbox",
  "reminders",
  "mornings",
  OTHER_NEED,
];

/** Theirs first, each once. */
export function examplesFor(
  needs: readonly OnboardingNeed[],
  hasOwnNeed: boolean,
): string[] {
  const theirs = needs.filter(
    (need): need is OnboardingNeed & Example => need in EXAMPLES,
  );
  const own: readonly Example[] = hasOwnNeed ? [OTHER_NEED] : [];
  return [...new Set<Example>([...theirs, ...own, ...ALWAYS])].map(
    (need) => EXAMPLES[need],
  );
}
