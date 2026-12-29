import {
  conversationListSlice,
  selectConversationArtifacts,
} from "@shared/conversation/list";
import type { ConversationListState } from "@shared/conversation/list.types";
import { useEffect } from "react";
import { create } from "zustand";
import type { IConversation } from "@/lib/db/chatDb";
import type {
  ReplyToMessageData,
  SelectedCalendarEventData,
} from "@/stores/composerStore.types";
import type { WorkflowData } from "@/types/features/workflowTypes";
import type { FileData } from "@/types/shared/fileTypes";

const loadChatDb = () => import("@/lib/db/chatDb");

// Optimistic message for new conversations (before conversation ID is assigned)
// These are stored in Zustand only to avoid IndexedDB pollution if not cleared properly
export interface OptimisticMessage {
  id: string; // Temporary optimistic ID
  conversationId: string | null; // null for new conversations, set for existing ones
  content: string;
  role: "user" | "assistant";
  createdAt: Date;
  fileIds?: string[];
  fileData?: FileData[];
  toolName?: string | null;
  toolCategory?: string | null;
  workflowId?: string | null;
  selectedWorkflow?: WorkflowData | null;
  selectedCalendarEvent?: SelectedCalendarEventData | null;
  replyToMessage?: ReplyToMessageData | null;
  metadata?: Record<string, unknown>;
  // The send never reached the backend. For a new conversation this bubble is
  // the only record of the message, so it is marked rather than cleared.
  failed?: boolean;
}

interface ChatState extends ConversationListState {
  hydrationCompleted: boolean; // True when IndexedDB hydration is done
  // Single optimistic message for new conversations (not yet persisted to IndexedDB)
  // Only ONE optimistic message can exist at a time - enforced by using single object instead of array
  optimisticMessage: OptimisticMessage | null;
  setHydrationCompleted: (completed: boolean) => void;
  // Optimistic message management for new conversations (single message only)
  setOptimisticMessage: (message: OptimisticMessage | null) => void;
  clearOptimisticMessage: () => void;
  /** Flag the optimistic message as undelivered, keeping it on screen. */
  markOptimisticMessageFailed: () => void;
}

export const useChatStore = create<ChatState>((set) => ({
  ...conversationListSlice(set),
  hydrationCompleted: false, // Becomes true when IndexedDB hydration is done
  // Single optimistic message for new conversations (prevents IndexedDB pollution)
  // Only one message at a time - enforced by type
  optimisticMessage: null,

  setHydrationCompleted: (completed) => set({ hydrationCompleted: completed }),

  // Set the single optimistic message (replaces any existing one)
  // Only one optimistic message can exist at a time
  setOptimisticMessage: (message) => set({ optimisticMessage: message }),

  // Clear the optimistic message (set to null)
  clearOptimisticMessage: () => set({ optimisticMessage: null }),

  markOptimisticMessageFailed: () =>
    set((state) => ({
      optimisticMessage: state.optimisticMessage
        ? { ...state.optimisticMessage, failed: true }
        : null,
    })),
}));

// Hydrate immediately on module load (before any React renders)
// This runs once when the module is first imported, AFTER the store is defined
let hydrationStarted = false;
const startHydration = async () => {
  if (hydrationStarted) return;
  hydrationStarted = true;

  try {
    const { db } = await loadChatDb();
    const conversations = await db.getAllConversations();

    useChatStore.getState().setConversations(conversations);

    // Seed the artifact lookup map from each conversation's persisted registry.
    useChatStore
      .getState()
      .setConversationArtifacts(
        Object.fromEntries(
          conversations.flatMap((conversation) =>
            conversation.artifacts?.length
              ? [[conversation.id, conversation.artifacts]]
              : [],
          ),
        ),
      );
  } catch (error) {
    console.error("Failed to hydrate from IndexedDB:", error);
  } finally {
    useChatStore.getState().setHydrationCompleted(true);
  }
};

// Start hydration immediately (client-side only)
if (typeof window !== "undefined") {
  void startHydration();
}

/** Path→SessionFile map for a conversation, for resolving message references. */
export const useConversationArtifacts = (conversationId: string) =>
  useChatStore(selectConversationArtifacts(conversationId));

function subscribeToChatDb(): () => void {
  const handleConversationAdded = (conversation: IConversation) => {
    useChatStore.getState().upsertConversations([conversation]);
  };
  const handleConversationUpdated = (conversation: IConversation) => {
    useChatStore.getState().upsertConversations([conversation]);
  };
  const handleConversationsUpsertedBulk = (conversations: IConversation[]) => {
    useChatStore.getState().upsertConversations(conversations);
  };
  const handleConversationDeleted = (conversationId: string) => {
    useChatStore.getState().removeConversation(conversationId);
  };
  const handleConversationsDeletedBulk = (conversationIds: string[]) => {
    for (const id of conversationIds) {
      useChatStore.getState().removeConversation(id);
    }
  };

  let active = true;
  let detach: (() => void) | undefined;

  void loadChatDb().then(({ dbEventEmitter }) => {
    if (!active) return;
    dbEventEmitter.on("conversationAdded", handleConversationAdded);
    dbEventEmitter.on("conversationUpdated", handleConversationUpdated);
    dbEventEmitter.on("conversationDeleted", handleConversationDeleted);
    dbEventEmitter.on(
      "conversationsUpsertedBulk",
      handleConversationsUpsertedBulk,
    );
    dbEventEmitter.on(
      "conversationsDeletedBulk",
      handleConversationsDeletedBulk,
    );

    detach = () => {
      dbEventEmitter.off("conversationAdded", handleConversationAdded);
      dbEventEmitter.off("conversationUpdated", handleConversationUpdated);
      dbEventEmitter.off("conversationDeleted", handleConversationDeleted);
      dbEventEmitter.off(
        "conversationsUpsertedBulk",
        handleConversationsUpsertedBulk,
      );
      dbEventEmitter.off(
        "conversationsDeletedBulk",
        handleConversationsDeletedBulk,
      );
    };
  });

  return () => {
    active = false;
    detach?.();
  };
}

// Event-driven synchronization with IndexedDB
// Hydration happens at module load (above), this just sets up event listeners
export const useChatStoreSync = () => {
  useEffect(() => subscribeToChatDb(), []);
};
