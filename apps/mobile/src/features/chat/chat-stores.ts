import type { SendMessageRequest } from "@gaia/shared/api/generated";
import {
  type ConversationListState,
  conversationListSlice,
  createLiveConversationStore,
} from "@gaia/shared/conversation/live";
import { create } from "zustand";

/** A message this device sent: the request it POSTs (resent unchanged on retry) and its UI state. */
export interface MobileSend {
  body: SendMessageRequest;
  sentAt: string;
  failed: boolean;
}

export const useConversationListStore = create<ConversationListState>((set) =>
  conversationListSlice(set),
);

export const liveStore = createLiveConversationStore<MobileSend>();

export const { useLiveConversationStore } = liveStore;

/** Forget every chat: the next person to sign in on this phone starts with none. */
export function clearChats(): void {
  useConversationListStore.setState(
    useConversationListStore.getInitialState(),
    true,
  );
  useLiveConversationStore.setState({ conversations: {} });
}
