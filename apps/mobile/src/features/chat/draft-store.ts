import { create } from "zustand";

interface DraftState {
  draft: string;
  setDraft: (draft: string) => void;
  append: (text: string) => void;
}

/** The message being written, outside the chat screen so a card can add to it. */
export const useDraftStore = create<DraftState>((set) => ({
  draft: "",
  setDraft: (draft) => set({ draft }),
  append: (text) =>
    set(({ draft }) => ({ draft: draft ? `${draft} ${text}` : text })),
}));

export const useAppendToInput = () => useDraftStore((state) => state.append);
