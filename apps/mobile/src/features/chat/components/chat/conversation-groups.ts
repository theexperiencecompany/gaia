import type { ConversationRecord } from "@gaia/shared/conversation/live";

export interface ConversationGroup {
  label: string;
  items: ConversationRecord[];
}

const DAY_MS = 24 * 60 * 60 * 1000;

function startOfDay(date: Date): number {
  const copy = new Date(date);
  copy.setHours(0, 0, 0, 0);
  return copy.getTime();
}

/** Group conversations newest-first into native sidebar sections. */
export function groupConversations(
  conversations: readonly ConversationRecord[],
  now: Date = new Date(),
): ConversationGroup[] {
  const today = startOfDay(now);
  const ordered = conversations
    .filter(({ listed }) => listed !== false)
    .sort((a, b) => b.updatedAt.getTime() - a.updatedAt.getTime());

  const buckets: Record<string, ConversationRecord[]> = {
    Today: [],
    Yesterday: [],
    "Previous 7 days": [],
    "Previous 30 days": [],
    Older: [],
  };

  for (const conversation of ordered) {
    const days = Math.floor(
      (today - startOfDay(conversation.updatedAt)) / DAY_MS,
    );
    if (days <= 0) buckets.Today.push(conversation);
    else if (days === 1) buckets.Yesterday.push(conversation);
    else if (days <= 7) buckets["Previous 7 days"].push(conversation);
    else if (days <= 30) buckets["Previous 30 days"].push(conversation);
    else buckets.Older.push(conversation);
  }

  return Object.entries(buckets)
    .filter(([, items]) => items.length > 0)
    .map(([label, items]) => ({ label, items }));
}

/** Compact trailing time for a sidebar row: "5:40 AM", "Yesterday", "Mon", or "Dec 12". */
export function conversationTrail(date: Date, now: Date = new Date()): string {
  const days = Math.round((startOfDay(now) - startOfDay(date)) / DAY_MS);
  if (days <= 0) {
    return date.toLocaleTimeString(undefined, {
      hour: "numeric",
      minute: "2-digit",
    });
  }
  if (days === 1) return "Yesterday";
  if (days <= 6)
    return date.toLocaleDateString(undefined, { weekday: "short" });
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
