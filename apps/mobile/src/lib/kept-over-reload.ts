import Storage from "expo-sqlite/kv-store";

const VERSION_KEY = "gaia.mobile.reloaded-for.v1";
const CHAT_KEY = "gaia.mobile.chat-to-reopen.v1";

/** The version the app last reloaded for. */
export const lastReload = {
  read: () => Storage.getItemSync(VERSION_KEY),
  write: (version: string) => Storage.setItemSync(VERSION_KEY, version),
};

/** Reopen this chat after the reload that follows; null opens none. */
export function keepChatOpen(conversationId: string | null): void {
  if (conversationId) Storage.setItemSync(CHAT_KEY, conversationId);
  else Storage.removeItemSync(CHAT_KEY);
}

/** The chat that was open before a reload, once. */
export function takeChatToReopen(): string | null {
  const conversationId = Storage.getItemSync(CHAT_KEY);
  if (conversationId) Storage.removeItemSync(CHAT_KEY);
  return conversationId;
}
