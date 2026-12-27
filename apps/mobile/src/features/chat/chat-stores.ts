import type { FileData, SendMessageRequest } from "@gaia/shared/api/generated";
import {
  type ConversationListState,
  conversationListSlice,
  createConversationPersistence,
  createLiveConversationStore,
  createTemporaryChats,
} from "@gaia/shared/conversation/live";
import { create } from "zustand";
import { takeChatToReopen } from "@/lib/kept-over-reload";
import { chatApi } from "./chat-api";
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

/** This phone's temporary chat. Kept in memory alone: closing the app loses it, and the server ends it once idle. */
export const temporaryChats = createTemporaryChats({
  saved: { read: () => null, write: () => undefined },
  endOnServer: chatApi.remove,
  forget: (conversationId) => {
    const { activeConversationId, setActiveConversationId } =
      useConversationListStore.getState();
    if (activeConversationId === conversationId) setActiveConversationId(null);
    useLiveConversationStore.getState().discard(conversationId);
  },
});

export const { useTemporaryChatStore } = temporaryChats;

// Going to any other chat leaves the temporary one, wherever that was asked for.
useConversationListStore.subscribe(({ activeConversationId }, previous) => {
  if (activeConversationId === previous.activeConversationId) return;
  const { chat } = useTemporaryChatStore.getState();
  // With none open, only another chat takes back the choice to make the new one temporary.
  const left = chat ? chat.id !== activeConversationId : activeConversationId;
  if (left) temporaryChats.end();
});

export const chatPersistence = createConversationPersistence<MobileSend>({
  store: liveStore,
  read: chatDb.screen,
  write: async (conversationId, screen) => {
    if (!temporaryChats.isTemporary(conversationId))
      await chatDb.saveScreen(conversationId, screen);
  },
  onError: reportStorageError,
});

/** Forget every chat: the next person to sign in on this phone starts with none. */
export function clearChats(): void {
  temporaryChats.end();
  chatPersistence.cancel();
  useConversationListStore.setState({
    conversations: [],
    activeConversationId: null,
    artifactsByConversation: {},
  });
  useLiveConversationStore.setState({ conversations: {} });
  chatDb.clear();
}
