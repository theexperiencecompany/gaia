import type { FileData, ReplyToMessageData } from "@gaia/shared/api/generated";
import { create } from "zustand";
import { chatDb } from "./chat-db";
import { reportStorageError, useConversationListStore } from "./chat-stores";

/** A file on the message being written: uploading, then known by the id the server gave it. */
export interface Attachment {
  /** This device's own id for it. */
  key: string;
  name: string;
  mimeType: string;
  /** Shown in place of the type icon, for a picture. */
  previewUri: string | null;
  uploaded: FileData | null;
}

/** The tool the message asks GAIA to use. */
export interface ChosenTool {
  name: string;
  category: string;
}

interface DraftState {
  tool: ChosenTool | null;
  setTool: (tool: ChosenTool | null) => void;
  attachments: readonly Attachment[];
  setAttachments: (
    change: (current: readonly Attachment[]) => readonly Attachment[],
  ) => void;
  /** The words being written, by chat; a chat not started yet has its own. */
  drafts: Readonly<Record<string, string>>;
  /** The message being replied to. */
  replyTo: ReplyToMessageData | null;
  setDraft: (draft: string) => void;
  setReplyTo: (replyTo: ReplyToMessageData | null) => void;
  append: (text: string) => void;
}

/** The chat not started yet, among the drafts. */
const NEW_CHAT = "";

const openChat = () =>
  useConversationListStore.getState().activeConversationId ?? NEW_CHAT;

const NOTHING_WRITTEN = {
  drafts: {},
  replyTo: null,
  tool: null,
  attachments: [],
} satisfies Partial<DraftState>;

/** The message being written, outside the chat screen so a card can add to it. */
export const useDraftStore = create<DraftState>((set) => ({
  ...NOTHING_WRITTEN,
  drafts: chatDb.drafts(),
  setTool: (tool) => set({ tool }),
  setAttachments: (change) =>
    set(({ attachments }) => ({ attachments: change(attachments) })),
  setReplyTo: (replyTo) => set({ replyTo }),
  setDraft: (draft) =>
    set(({ drafts }) => ({ drafts: { ...drafts, [openChat()]: draft } })),
  append: (text) =>
    set(({ drafts }) => {
      const written = drafts[openChat()];
      return {
        drafts: {
          ...drafts,
          [openChat()]: written ? `${written} ${text}` : text,
        },
      };
    }),
}));

/** The chats whose words are only on the screen, because saving them failed. */
const unsaved = new Set<string>();

// With every letter: the app can be closed at any moment.
useDraftStore.subscribe(({ drafts }, previous) => {
  if (drafts === previous.drafts) return;
  for (const [key, text] of Object.entries(drafts)) {
    if (text === previous.drafts[key]) continue;
    unsaved.delete(key);
    try {
      chatDb.saveDraft(key, text);
    } catch (error) {
      if (text) unsaved.add(key);
      reportStorageError(error);
    }
  }
});

/** The words being written in the open chat. */
export function useDraft(): string {
  const key = useConversationListStore(
    ({ activeConversationId }) => activeConversationId ?? NEW_CHAT,
  );
  return useDraftStore(({ drafts }) => drafts[key] ?? "");
}

/** Whether a restart would lose something being written: a file, a tool or a reply, or words that could not be saved. */
export function hasUnsavedDraft(): boolean {
  const { attachments, tool, replyTo } = useDraftStore.getState();
  return Boolean(unsaved.size > 0 || attachments.length > 0 || tool || replyTo);
}

/** Forget what was being written in chats that are deleted. */
export const dropDrafts = (conversationIds: readonly string[]) =>
  useDraftStore.setState(({ drafts }) => ({
    drafts: {
      ...drafts,
      ...Object.fromEntries(
        conversationIds.filter((id) => drafts[id]).map((id) => [id, ""]),
      ),
    },
  }));

/** Forget everything being written; the phone's copy goes with the chats. */
export function forgetDrafts(): void {
  unsaved.clear();
  useDraftStore.setState(NOTHING_WRITTEN);
}

export const useAppendToInput = () => useDraftStore((state) => state.append);
