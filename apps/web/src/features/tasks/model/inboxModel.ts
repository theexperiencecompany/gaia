import type { MailGroup, ReplyKind } from "@shared/api/generated";

export const GROUP_TITLES: Record<MailGroup, string> = {
  customers: "Customers",
  people: "People",
  calendar: "Calendar",
  receipts: "Receipts",
  alerts: "Alerts",
  newsletters: "Newsletters",
  other: "Everything else",
};

interface HabitWords {
  /** The kind as a switch's name. */
  title: string;
  /** What it covers, in a few words. */
  about: string;
}

/** Only the kinds that bind the user to nothing may go by themselves. */
const HABIT_WORDS: Record<Exclude<ReplyKind, "other">, HabitWords> = {
  thanks: { title: "Thank-yous", about: "Says thanks or that it arrived" },
  answer: { title: "Quick answers", about: "Gives a fact I already know" },
  follow_up: {
    title: "Reminders",
    about: "Nudges people who haven't answered",
  },
};

export const habitWords = (kind: ReplyKind): HabitWords | undefined =>
  kind === "other" ? undefined : HABIT_WORDS[kind];
