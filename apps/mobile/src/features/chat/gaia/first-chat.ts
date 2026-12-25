import type { ChatListRow } from "../components/chat/chat-rows";

/**
 * What tapping a chip does in the chat onboarding opens: a job starts at once, and the last chip,
 * always the way to say something else, only asks for their words. After their first message, and
 * in any other chat, a chip fills the message box.
 */
export function tapOnFirstChip(
  action: string,
  rows: readonly ChatListRow[],
): "send" | "ask" | "fill" {
  if (rows.some(({ type }) => type === "user" || type === "pending"))
    return "fill";
  const opening = rows.filter((row) => row.type === "ai").at(-1);
  return opening?.followUps.at(-1) === action ? "ask" : "send";
}
