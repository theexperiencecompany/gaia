import { useChatStore } from "@/stores/chatStore";

/**
 * Prepares the app for a new chat by clearing relevant Zustand state.
 * Call this BEFORE navigating to /c to ensure messages clear immediately.
 */
export const prepareNewChat = () => {
  void import("@/features/chat/live/temporaryChat").then(
    ({ temporaryChats }) => {
      temporaryChats.end();
    },
  );
  useChatStore.getState().setActiveConversationId(null);
  useChatStore.getState().clearOptimisticMessage();
};
