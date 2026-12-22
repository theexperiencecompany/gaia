import type { ReplyToMessageData } from "@gaia/shared/api/generated";
import { create } from "zustand";

interface DraftState {
  draft: string;
  /** The message being replied to. */
  replyTo: ReplyToMessageData | null;
  setDraft: (draft: string) => void;
  setReplyTo: (replyTo: ReplyToMessageData | null) => void;
  append: (text: string) => void;
}

/** The message being written, outside the chat screen so a card can add to it. */
export const useDraftStore = create<DraftState>((set) => ({
  draft: "",
  replyTo: null,
  setReplyTo: (replyTo) => set({ replyTo }),
  setDraft: (draft) => set({ draft }),
  append: (text) =>
    set(({ draft }) => ({ draft: draft ? `${draft} ${text}` : text })),
}));

export const useAppendToInput = () => useDraftStore((state) => state.append);
