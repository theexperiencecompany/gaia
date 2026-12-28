import type { TemporaryChat } from "@gaia/shared/api/generated";
import {
  temporaryChats,
  useTemporaryChatStore,
} from "@/features/chat/chat-stores";

/** What a chat shows of being temporary, and what can be done about it. */
export interface TemporaryStage {
  /** The kind the new chat will be; null for an ordinary one. */
  next: TemporaryChat | null;
  /** The chat on screen is temporary. */
  isOpen: boolean;
  /** It ended while it was on screen. */
  isOver: boolean;
  onToggle: () => void;
  onUsesMemory: (usesMemory: boolean) => void;
  onEnd: () => void;
}

/** This phone's temporary chat, for the chat screen. */
export function useTemporaryStage(): TemporaryStage {
  const { next, chat } = useTemporaryChatStore();
  return {
    next,
    isOpen: chat !== null,
    isOver: chat?.isOver === true,
    onToggle: next ? temporaryChats.unchoose : temporaryChats.choose,
    onUsesMemory: temporaryChats.setUsesMemory,
    onEnd: temporaryChats.end,
  };
}
