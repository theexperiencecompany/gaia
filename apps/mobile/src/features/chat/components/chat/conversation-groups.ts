import type { Conversation } from "@/features/chat/types";

export interface ConversationGroup {
  label: string;
  items: Conversation[];
}

const DAY_MS = 24 * 60 * 60 * 1000;

function startOfDay(date: Date): number {
  const copy = new Date(date);
  copy.setHours(0, 0, 0, 0);
  return copy.getTime();
}

/** Group conversations newest-first into native sidebar sections. */
export function groupConversations(
  conversations: readonly Conversation[],
  now: Date = new Date(),
): ConversationGroup[] {
  const today = startOfDay(now);
  const ordered = [...conversations].sort((a, b) => {
    const aTime = new Date(a.updatedAt).getTime();
    const bTime = new Date(b.updatedAt).getTime();
    return (
      (Number.isNaN(bTime) ? 0 : bTime) - (Number.isNaN(aTime) ? 0 : aTime)
    );
  });

  const buckets: Record<string, Conversation[]> = {
    Today: [],
    Yesterday: [],
    "Previous 7 days": [],
    "Previous 30 days": [],
    Older: [],
  };

  for (const conversation of ordered) {
    const time = new Date(conversation.updatedAt).getTime();
    const days = Number.isNaN(time)
      ? Number.POSITIVE_INFINITY
      : Math.floor((today - startOfDay(new Date(time))) / DAY_MS);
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
export function conversationTrail(iso: string, now: Date = new Date()): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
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
