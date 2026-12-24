import type { FileData, SendMessageRequest } from "@gaia/shared/api/generated";
import {
  type ConversationListState,
  conversationListSlice,
  createConversationPersistence,
  createLiveConversationStore,
} from "@gaia/shared/conversation/live";
import { create } from "zustand";
import { takeChatToReopen } from "@/lib/kept-over-reload";
import { chatDb } from "./chat-db";

/** A message this device sent: the request it POSTs (resent unchanged on retry) and its UI state. */
export interface MobileSend {
  body: SendMessageRequest;
  sentAt: string;
  /** What the bubble shows before the server echoes the message. */
  files: readonly FileData[];
  failed: boolean;
}

export const reportStorageError = (error: unknown) =>
  console.error("[chat] could not save chats on this phone:", error);

/** The chat list, starting from what this phone saved. */
export const useConversationListStore = create<ConversationListState>(
  (set) => ({
    ...conversationListSlice(set),
    conversations: chatDb.conversations(),
    activeConversationId: takeChatToReopen(),
  }),
);

// Every change to the list reaches the phone's copy here, whoever made it.
useConversationListStore.subscribe(({ conversations }, previous) => {
  if (conversations === previous.conversations) return;
  const before = new Map(
    previous.conversations.map((record) => [record.id, record]),
  );
  const changed = conversations.filter(
    (record) => before.get(record.id) !== record,
  );
  for (const { id } of conversations) before.delete(id);
  if (changed.length > 0)
    chatDb.saveConversations(changed).catch(reportStorageError);
  if (before.size > 0)
    chatDb.removeConversations([...before.keys()]).catch(reportStorageError);
});

export const liveStore = createLiveConversationStore<MobileSend>();

export const { useLiveConversationStore } = liveStore;

export const chatPersistence = createConversationPersistence<MobileSend>({
  store: liveStore,
  read: chatDb.screen,
  write: chatDb.saveScreen,
  onError: reportStorageError,
});

/** Forget every chat: the next person to sign in on this phone starts with none. */
export function clearChats(): void {
  chatPersistence.cancel();
  useConversationListStore.setState({
    conversations: [],
    activeConversationId: null,
    artifactsByConversation: {},
  });
  useLiveConversationStore.setState({ conversations: {} });
  chatDb.clear();
}
