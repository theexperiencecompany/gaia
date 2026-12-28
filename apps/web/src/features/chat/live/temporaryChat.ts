import {
  createTemporaryChats,
  type OpenTemporaryChat,
} from "@shared/conversation/live";
import { chatApi } from "@/features/chat/api/chatApi";
import { unsavedChat } from "@/lib/unsavedChat";
import { useChatStore } from "@/stores/chatStore";
import { useComposerStore } from "@/stores/composerStore";
import { useLiveConversationStore } from "./liveConversationStore";

/** Kept for this tab alone, so a reload finds the chat and a closed tab leaves nothing. */
const STORAGE_KEY = "gaia_temporary_chat";

function readSaved(): OpenTemporaryChat | null {
  try {
    const saved = globalThis.sessionStorage?.getItem(STORAGE_KEY);
    return saved ? JSON.parse(saved) : null;
  } catch {
    // Storage is blocked: a reload loses the chat, and the server ends it once idle.
    return null;
  }
}

function writeSaved(chat: OpenTemporaryChat | null): void {
  try {
    if (chat) sessionStorage.setItem(STORAGE_KEY, JSON.stringify(chat));
    else sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // As in readSaved.
  }
}

/** This tab's temporary chat. */
export const temporaryChats = createTemporaryChats({
  saved: { read: readSaved, write: writeSaved },
  endOnServer: chatApi.endTemporaryChat,
  forget: (conversationId) => {
    const { activeConversationId, setActiveConversationId } =
      useChatStore.getState();
    if (activeConversationId === conversationId) setActiveConversationId(null);
    useLiveConversationStore.getState().discard(conversationId);
  },
});

export const { useTemporaryChatStore } = temporaryChats;

const keepOffDevice = () => {
  unsavedChat.set(temporaryChats.isWriting());
  // Words saved before the chat was made temporary go at once, not with the next letter.
  useComposerStore.setState(({ inputText }) => ({ inputText }));
};
keepOffDevice();
useTemporaryChatStore.subscribe(keepOffDevice);
