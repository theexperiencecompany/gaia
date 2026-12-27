/**
 * The one temporary chat a device can have: chosen before its first message, said to be temporary in
 * every message after, and ended when the user leaves it. The device saves none of what is said in it.
 */
import { create } from "zustand";
import { ApiError } from "../api/apiError";
import type { TemporaryChat, TemporarySend } from "../api/generated";

/** The code the API answers a message with when its temporary chat has ended. */
export const TEMPORARY_CHAT_ENDED = "temporary_chat_ended";

export interface OpenTemporaryChat {
  id: string;
  kind: TemporaryChat;
  /** The server has it, so its next messages may only continue it. */
  isOnServer: boolean;
  /** It ended while it was on screen; nothing more can be said in it. */
  isOver: boolean;
}

export interface TemporaryChatState {
  /** The kind the next new chat will be; null for an ordinary one. */
  next: TemporaryChat | null;
  chat: OpenTemporaryChat | null;
}

export interface TemporaryChatPorts {
  /** What a reload of the app may bring back: which chat it was, never what was said. */
  saved: {
    read: () => OpenTemporaryChat | null;
    write: (chat: OpenTemporaryChat | null) => void;
  };
  endOnServer: (conversationId: string) => Promise<unknown>;
  /** Drop everything this device holds of the chat. */
  forget: (conversationId: string) => void;
}

const isTemporaryChatEnded = (error: unknown): boolean =>
  error instanceof ApiError && error.code === TEMPORARY_CHAT_ENDED;

export function createTemporaryChats({
  saved,
  endOnServer,
  forget,
}: TemporaryChatPorts) {
  const useTemporaryChatStore = create<TemporaryChatState>(() => ({
    next: null,
    chat: saved.read(),
  }));
  const { getState, setState } = useTemporaryChatStore;
  /** Every one of this session: a save still queued when its chat ended must not land. */
  const ids = new Set<string>();
  const open = getState().chat;
  if (open) ids.add(open.id);

  function setChat(chat: OpenTemporaryChat | null): void {
    setState({ chat });
    saved.write(chat);
  }

  /** Change the open chat, unless it is another one by now. */
  function change(id: string, changes: Partial<OpenTemporaryChat>): void {
    const { chat } = getState();
    if (chat?.id === id) setChat({ ...chat, ...changes });
  }

  return {
    useTemporaryChatStore,

    /** Make the next new chat a temporary one, without memories until the user turns them on. */
    choose: () => setState({ next: "without_memory" }),
    unchoose: () => setState({ next: null }),
    setUsesMemory: (usesMemory: boolean) =>
      setState({ next: usesMemory ? "with_memory" : "without_memory" }),

    /** Whether nothing of this chat may be saved on the device. */
    isTemporary: (conversationId: string | null): boolean =>
      conversationId !== null && ids.has(conversationId),

    /** Whether what is being written now belongs to a temporary chat, started or not. */
    isWriting: (): boolean => {
      const { next, chat } = getState();
      return next !== null || chat !== null;
    },

    /** The new chat just minted is the temporary one chosen; false when none was. */
    begin: (id: string): boolean => {
      const { next } = getState();
      if (!next) return false;
      ids.add(id);
      setState({ next: null });
      setChat({ id, kind: next, isOnServer: false, isOver: false });
      return true;
    },

    /** What a message into this chat says of it; undefined in an ordinary chat. */
    sendAs: (conversationId: string): TemporarySend | undefined => {
      const { chat } = getState();
      if (chat?.id !== conversationId)
        // One this session ended: it must be refused, never opened again.
        return ids.has(conversationId) ? "continue" : undefined;
      return chat.isOnServer ? "continue" : chat.kind;
    },

    accepted: (id: string) => change(id, { isOnServer: true }),

    /** Take a failed send's reason: a chat that ended elsewhere, or was left idle, is over. */
    refused: (id: string, error: unknown): void => {
      if (isTemporaryChatEnded(error)) change(id, { isOver: true });
    },

    /** Undo begin: its first message never opened it, so the next one still can. */
    abandon: (id: string): void => {
      const { chat } = getState();
      if (chat?.id !== id) return;
      setChat(null);
      setState({ next: chat.kind });
    },

    /** The user left it: gone here at once, and on the server when GAIA has finished what it was doing. */
    end: (): void => {
      const { chat } = getState();
      setState({ next: null });
      if (!chat) return;
      setChat(null);
      forget(chat.id);
      if (!chat.isOver)
        // Unreachable, the server ends it by itself once it has been idle long enough.
        endOnServer(chat.id).catch((error: unknown) =>
          console.error(
            "[conversation] a temporary chat was not ended:",
            error,
          ),
        );
    },
  };
}
