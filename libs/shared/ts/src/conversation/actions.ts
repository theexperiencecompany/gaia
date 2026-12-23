import type {
  ConversationListState,
  ConversationRecord,
  ConversationStorage,
} from "./list.types";

export interface ConversationActionPorts {
  list: () => ConversationListState;
  storage: Pick<ConversationStorage, "update" | "remove">;
  star: (conversationId: string, starred: boolean) => Promise<unknown>;
  rename: (conversationId: string, title: string) => Promise<unknown>;
  markRead: (conversationId: string) => Promise<unknown>;
  markUnread: (conversationId: string) => Promise<unknown>;
  remove: (conversationId: string) => Promise<unknown>;
}

/** What the user does to a conversation in the list: it shows at once, and is undone when the server refuses. */
export function createConversationActions({
  list,
  storage,
  star,
  rename,
  markRead,
  markUnread,
  remove: removeOnServer,
}: ConversationActionPorts) {
  const find = (conversationId: string) =>
    list().conversations.find(({ id }) => id === conversationId);

  async function change(
    conversationId: string,
    updates: Partial<ConversationRecord>,
    send: () => Promise<unknown>,
  ): Promise<void> {
    const before = find(conversationId);
    list().updateConversation(conversationId, updates);
    try {
      await send();
    } catch (error) {
      if (before)
        list().updateConversation(
          conversationId,
          Object.fromEntries(
            Object.keys(updates).map((field) => [
              field,
              before[field as keyof ConversationRecord],
            ]),
          ),
        );
      throw error;
    }
    await storage.update(conversationId, updates);
  }

  const setUnread = (conversationId: string, isUnread: boolean) =>
    change(conversationId, { isUnread }, () =>
      (isUnread ? markUnread : markRead)(conversationId),
    );

  return {
    setStarred: (conversationId: string, starred: boolean) =>
      change(conversationId, { starred }, () => star(conversationId, starred)),

    rename: (conversationId: string, title: string) =>
      change(conversationId, { title, description: title }, () =>
        rename(conversationId, title),
      ),

    setUnread,

    /** Show a conversation; opening an unread one reads it. */
    open: async (conversationId: string | null): Promise<void> => {
      list().setActiveConversationId(conversationId);
      if (conversationId && find(conversationId)?.isUnread)
        await setUnread(conversationId, false);
    },

    remove: async (conversationId: string): Promise<void> => {
      const before = find(conversationId);
      list().removeConversation(conversationId);
      try {
        await removeOnServer(conversationId);
      } catch (error) {
        if (before) list().upsertConversations([before]);
        throw error;
      }
      await storage.remove([conversationId]);
    },
  };
}
