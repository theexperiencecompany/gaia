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

/** A message as it left the composer. */
export interface TakenDraft {
  text: string;
  replyTo: ReplyToMessageData | null;
  attachments: readonly Attachment[];
  tool: ChosenTool | null;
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
  /** Take the message out of the composer to send it. */
  take: () => TakenDraft;
  /**
   * Put back a message GAIA refused, ahead of anything written since. Its words go to the chat it
   * was sent in, or to the new chat when that one is gone, with whatever was typed there since.
   */
  giveBack: (
    refused: TakenDraft,
    sentIn: { conversationId: string; isGone: boolean },
  ) => void;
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
export const useDraftStore = create<DraftState>((set, get) => ({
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
  take: () => {
    const { drafts, replyTo, attachments, tool } = get();
    set({
      drafts: { ...drafts, [openChat()]: "" },
      replyTo: null,
      attachments: [],
      tool: null,
    });
    const text = (drafts[openChat()] ?? "").trim();
    return { text, replyTo, attachments, tool };
  },
  giveBack: (
    { text, replyTo, attachments, tool },
    { conversationId, isGone },
  ) =>
    set((now) => {
      const key = isGone ? NEW_CHAT : conversationId;
      const since = isGone ? now.drafts[conversationId] : undefined;
      return {
        drafts: {
          ...now.drafts,
          [conversationId]: "",
          [key]: [text, now.drafts[key], since].filter(Boolean).join("\n"),
        },
        // It answers a message of its own chat, so it means nothing in another.
        replyTo: now.replyTo ?? (key === openChat() ? replyTo : null),
        attachments: [...attachments, ...now.attachments],
        tool: now.tool ?? tool,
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
        conversationIds.flatMap((id) => (drafts[id] ? [[id, ""]] : [])),
      ),
    },
  }));

/** Forget everything being written; the phone's copy goes with the chats. */
export function forgetDrafts(): void {
  unsaved.clear();
  useDraftStore.setState(NOTHING_WRITTEN);
}

export const useAppendToInput = () => useDraftStore((state) => state.append);
