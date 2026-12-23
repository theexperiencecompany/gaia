import { dayName, TODAY, YESTERDAY } from "../utils/dateUtils";
import type { ConversationRecord } from "./list.types";

const DAY_MS = 24 * 60 * 60 * 1000;
const TIME_FRAMES = [
  TODAY,
  YESTERDAY,
  "Previous 7 days",
  "Previous 30 days",
  "All time",
];

export interface ConversationSection {
  label: string;
  conversations: ConversationRecord[];
}

function timeFrame(date: Date, now: Date): string {
  const named = dayName(date, now);
  if (named === TODAY || named === YESTERDAY) return named;
  const age = now.getTime() - date.getTime();
  if (age <= 7 * DAY_MS) return "Previous 7 days";
  return age <= 30 * DAY_MS ? "Previous 30 days" : "All time";
}

/** The chat list's sections in order, each newest first: what GAIA started, the starred, then by when they began. */
export function conversationSections(
  conversations: readonly ConversationRecord[],
  now: Date = new Date(),
): ConversationSection[] {
  const newest = conversations
    .filter(({ listed }) => listed !== false)
    .sort((a, b) => b.createdAt.getTime() - a.createdAt.getTime());
  const own = newest.filter(({ isSystemGenerated }) => !isSystemGenerated);
  return [
    {
      label: "Created by GAIA",
      conversations: newest.filter(
        ({ isSystemGenerated }) => isSystemGenerated,
      ),
    },
    {
      label: "Starred Chats",
      conversations: own.filter(({ starred }) => starred),
    },
    ...TIME_FRAMES.map((label) => ({
      label,
      conversations: own.filter(
        ({ createdAt }) => timeFrame(createdAt, now) === label,
      ),
    })),
  ].filter((section) => section.conversations.length > 0);
}
