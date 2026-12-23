import type { FileData, ReplyToMessageData } from "@gaia/shared/api/generated";
import { create } from "zustand";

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
  tool: null,
  setTool: (tool) => set({ tool }),
  attachments: [],
  setAttachments: (change) =>
    set(({ attachments }) => ({ attachments: change(attachments) })),
  setReplyTo: (replyTo) => set({ replyTo }),
  setDraft: (draft) => set({ draft }),
  append: (text) =>
    set(({ draft }) => ({ draft: draft ? `${draft} ${text}` : text })),
}));

export const useAppendToInput = () => useDraftStore((state) => state.append);
