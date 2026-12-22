import {
  type ConversationRecord,
  conversationSections,
} from "@gaia/shared/conversation/live";

export type SidebarRow =
  | { kind: "section"; key: string; label: string; isOpen: boolean }
  | { kind: "chat"; key: string; conversation: ConversationRecord };

/** The sections as flat rows, a closed one without its chats. A search shows its matches alone. */
export function sidebarRows(
  conversations: readonly ConversationRecord[],
  closed: ReadonlySet<string>,
  query: string,
): SidebarRow[] {
  const wanted = query.trim().toLowerCase();
  if (wanted)
    return conversations
      .filter(
        ({ listed, title }) =>
          listed !== false && title.toLowerCase().includes(wanted),
      )
      .map((conversation) => ({
        kind: "chat",
        key: conversation.id,
        conversation,
      }));
  return conversationSections(conversations).flatMap(
    ({ label, conversations: chats }): SidebarRow[] => {
      const isOpen = !closed.has(label);
      return [
        { kind: "section", key: label, label, isOpen },
        ...(isOpen ? chats : []).map(
          (conversation): SidebarRow => ({
            kind: "chat",
            key: `${label}-${conversation.id}`,
            conversation,
          }),
        ),
      ];
    },
  );
}
