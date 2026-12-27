import type { FileData, ReplyToMessageData } from "@gaia/shared/api/generated";
import { create } from "zustand";
import { chatDb } from "./chat-db";
import {
  reportStorageError,
  temporaryChats,
  useConversationListStore,
  useTemporaryChatStore,
} from "./chat-stores";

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

/** What goes with the words of a message being written. */
interface Extras {
  /** The message being replied to. */
  replyTo: ReplyToMessageData | null;
  attachments: readonly Attachment[];
  tool: ChosenTool | null;
}

/** A message as it left the composer. */
export interface TakenDraft extends Extras {
  text: string;
}

interface DraftState {
  /** The words being written, by chat; a chat not started yet has its own. */
  drafts: Readonly<Record<string, string>>;
  /** What goes with those words, by chat; never saved, so it ends with the app. */
  extras: Readonly<Record<string, Extras>>;
  /** How much of a chat's words GAIA gave back, so the next refused message goes after them. */
  givenBack: Readonly<Record<string, string>>;
  setTool: (tool: ChosenTool | null) => void;
  addAttachment: (file: Attachment) => void;
  /** Change a file in whichever chat holds it, or drop it with null. */
  changeAttachment: (
    key: string,
    change: (file: Attachment) => Attachment | null,
  ) => void;
  setDraft: (draft: string) => void;
  setReplyTo: (replyTo: ReplyToMessageData | null) => void;
  append: (text: string) => void;
  /** Take the message out of the composer to send it. */
  take: () => TakenDraft;
  /** Put a message GAIA refused back in its chat, after any refused before it and ahead of the rest. */
  giveBack: (refused: TakenDraft, conversationId: string) => void;
  /** Move what is written in a chat that never started to the new chat, ahead of what is there. */
  moveToNewChat: (conversationId: string) => void;
}

/** The chat not started yet, among the drafts. */
const NEW_CHAT = "";

const openChat = () =>
  useConversationListStore.getState().activeConversationId ?? NEW_CHAT;

const NO_EXTRAS: Extras = { replyTo: null, attachments: [], tool: null };

const NOTHING_WRITTEN = {
  drafts: {},
  extras: {},
  givenBack: {},
} satisfies Partial<DraftState>;

const lines = (...parts: (string | undefined)[]) =>
  parts.filter(Boolean).join("\n");

/** Two sets of extras as one; the first set's files come first, the second's choices win. */
const joinExtras = (first: Extras, second: Extras): Extras => ({
  replyTo: second.replyTo ?? first.replyTo,
  attachments: [...first.attachments, ...second.attachments],
  tool: second.tool ?? first.tool,
});

type Written = Pick<DraftState, "drafts" | "extras" | "givenBack">;

/** The change that leaves one chat's box empty. */
const emptied = ({ drafts, extras, givenBack }: Written, key: string) => ({
  drafts: { ...drafts, [key]: "" },
  extras: { ...extras, [key]: NO_EXTRAS },
  givenBack: { ...givenBack, [key]: "" },
});

/** The message being written, outside the chat screen so a card can add to it. */
export const useDraftStore = create<DraftState>((set, get) => {
  /** Change what goes with the words in the open chat. */
  const setExtras = (change: (current: Extras) => Partial<Extras>) =>
    set(({ extras }) => {
      const current = extras[openChat()] ?? NO_EXTRAS;
      return {
        extras: {
          ...extras,
          [openChat()]: { ...current, ...change(current) },
        },
      };
    });
  return {
    ...NOTHING_WRITTEN,
    drafts: chatDb.drafts(),
    setTool: (tool) => setExtras(() => ({ tool })),
    setReplyTo: (replyTo) => setExtras(() => ({ replyTo })),
    addAttachment: (file) =>
      setExtras(({ attachments }) => ({ attachments: [...attachments, file] })),
    changeAttachment: (key, change) =>
      set(({ extras }) => ({
        extras: Object.fromEntries(
          Object.entries(extras).map(([chat, held]) => [
            chat,
            {
              ...held,
              attachments: held.attachments.flatMap((file) =>
                file.key === key ? (change(file) ?? []) : file,
              ),
            },
          ]),
        ),
      })),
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
      const now = get();
      const key = openChat();
      set(emptied(now, key));
      return {
        text: (now.drafts[key] ?? "").trim(),
        ...(now.extras[key] ?? NO_EXTRAS),
      };
    },
    giveBack: ({ text, ...refused }, key) =>
      set(({ drafts, extras, givenBack }) => {
        const draft = drafts[key] ?? "";
        const before = givenBack[key] ?? "";
        // Edited since, what was given back is theirs, and this goes ahead of it.
        const isUntouched = draft === before || draft.startsWith(`${before}\n`);
        const given = isUntouched ? lines(before, text) : text;
        const rest = isUntouched
          ? draft.slice(before.length).replace(/^\n/, "")
          : draft;
        return {
          drafts: { ...drafts, [key]: lines(given, rest) },
          extras: {
            ...extras,
            [key]: joinExtras(refused, extras[key] ?? NO_EXTRAS),
          },
          givenBack: { ...givenBack, [key]: given },
        };
      }),
    moveToNewChat: (key) =>
      set((now) => {
        const { drafts, extras, givenBack } = emptied(now, key);
        return {
          drafts: {
            ...drafts,
            [NEW_CHAT]: lines(now.drafts[key], drafts[NEW_CHAT]),
          },
          extras: {
            ...extras,
            // A reply answers a message of the chat that is gone.
            [NEW_CHAT]: joinExtras(
              { ...(now.extras[key] ?? NO_EXTRAS), replyTo: null },
              extras[NEW_CHAT] ?? NO_EXTRAS,
            ),
          },
          givenBack,
        };
      }),
  };
});

/** The chats whose words are only on the screen, because saving them failed. */
const unsaved = new Set<string>();

/** Whether what is written there is for a temporary chat, of which this phone saves nothing. */
const isTemporaryDraft = (key: string) =>
  key === NEW_CHAT
    ? useTemporaryChatStore.getState().next !== null
    : temporaryChats.isTemporary(key);

function save(key: string, text: string): void {
  unsaved.delete(key);
  try {
    chatDb.saveDraft(key, isTemporaryDraft(key) ? "" : text);
  } catch (error) {
    if (text) unsaved.add(key);
    reportStorageError(error);
  }
}

// With every letter: the app can be closed at any moment.
useDraftStore.subscribe(({ drafts }, previous) => {
  if (drafts === previous.drafts) return;
  for (const [key, text] of Object.entries(drafts))
    if (text !== previous.drafts[key]) save(key, text);
});

useTemporaryChatStore.subscribe(({ next, chat }, previous) => {
  // Words saved before the new chat was made temporary go, and come back if it no longer is.
  if ((next === null) !== (previous.next === null))
    save(NEW_CHAT, useDraftStore.getState().drafts[NEW_CHAT] ?? "");
  if (previous.chat && previous.chat.id !== chat?.id)
    dropDrafts([previous.chat.id]);
});

const useOpenChat = () =>
  useConversationListStore(
    ({ activeConversationId }) => activeConversationId ?? NEW_CHAT,
  );

/** The words being written in the open chat. */
export function useDraft(): string {
  const key = useOpenChat();
  return useDraftStore(({ drafts }) => drafts[key] ?? "");
}

/** What goes with the words being written in the open chat. */
export function useWritten(): Extras {
  const key = useOpenChat();
  return useDraftStore(({ extras }) => extras[key] ?? NO_EXTRAS);
}

/** The files on the message being written in the open chat. */
export const openAttachments = () =>
  (useDraftStore.getState().extras[openChat()] ?? NO_EXTRAS).attachments;

/** Whether a restart would lose something being written: a temporary chat, a file, a tool or a reply, or words that could not be saved. */
export function hasUnsavedDraft(): boolean {
  return (
    temporaryChats.isWriting() ||
    unsaved.size > 0 ||
    Object.values(useDraftStore.getState().extras).some(
      ({ attachments, tool, replyTo }) =>
        attachments.length > 0 || tool || replyTo,
    )
  );
}

/** Forget what was being written in chats that are deleted. */
export function dropDrafts(conversationIds: readonly string[]): void {
  const deleted = new Set(conversationIds);
  useDraftStore.setState(({ drafts, extras }) => ({
    extras: Object.fromEntries(
      Object.entries(extras).filter(([id]) => !deleted.has(id)),
    ),
    drafts: Object.fromEntries(
      Object.entries(drafts).map(([id, text]) => [
        id,
        deleted.has(id) ? "" : text,
      ]),
    ),
  }));
}

/** Forget everything being written; the phone's copy goes with the chats. */
export function forgetDrafts(): void {
  unsaved.clear();
  useDraftStore.setState(NOTHING_WRITTEN);
}

export const useAppendToInput = () => useDraftStore((state) => state.append);
