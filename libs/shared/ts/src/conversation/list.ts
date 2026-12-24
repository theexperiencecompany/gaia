import type {
  ArtifactRegistryEntry,
  ConversationSummary,
  ConversationSyncRow,
} from "../api/generated";
import type { SessionFile } from "../artifacts/types";
import type { ConversationListState, ConversationRecord } from "./list.types";

const UNTITLED = "Untitled conversation";

const EMPTY_LIST = {
  conversations: [],
  activeConversationId: null,
  artifactsByConversation: {},
};

type SetListState = (
  update: (state: ConversationListState) => Partial<ConversationListState>,
) => void;

/** The chat list's state and the changes to it, for a client's zustand store. */
export const conversationListSlice = (
  set: SetListState,
): ConversationListState => ({
  ...EMPTY_LIST,

  setConversations: (conversations) =>
    set(() => ({ conversations: [...conversations] })),

  upsertConversations: (incoming) =>
    set((state) => {
      const byId = new Map(
        incoming.map((conversation) => [conversation.id, conversation]),
      );
      const conversations = state.conversations.map((existing) => {
        const replacement = byId.get(existing.id);
        byId.delete(existing.id);
        return replacement ?? existing;
      });
      return { conversations: [...conversations, ...byId.values()] };
    }),

  updateConversation: (conversationId, updates) =>
    set((state) => ({
      conversations: state.conversations.map((conversation) =>
        conversation.id === conversationId
          ? { ...conversation, ...updates }
          : conversation,
      ),
    })),

  removeConversation: (conversationId) =>
    set((state) => ({
      conversations: state.conversations.filter(
        ({ id }) => id !== conversationId,
      ),
      activeConversationId:
        state.activeConversationId === conversationId
          ? null
          : state.activeConversationId,
    })),

  // A registry entry names no conversation; stamping it makes every file's address complete.
  setConversationArtifacts: (artifactsByConversation) =>
    set((state) => ({
      artifactsByConversation: {
        ...state.artifactsByConversation,
        ...Object.fromEntries(
          Object.entries(artifactsByConversation).map(([id, artifacts]) => [
            id,
            Object.fromEntries(
              artifacts.flatMap((artifact) =>
                artifact?.path
                  ? [[artifact.path, { ...artifact, session_id: id }]]
                  : [],
              ),
            ),
          ]),
        ),
      },
    })),

  setActiveConversationId: (id) => set(() => ({ activeConversationId: id })),
});

// One empty map, so a conversation without files never re-renders its readers.
const NO_FILES: Record<string, SessionFile> = {};

/** A conversation's files by path. */
export const selectConversationArtifacts =
  (conversationId: string) => (state: ConversationListState) =>
    state.artifactsByConversation[conversationId] ?? NO_FILES;

type SummaryFields = Pick<
  ConversationSummary,
  | "conversation_id"
  | "description"
  | "starred"
  | "is_system_generated"
  | "system_purpose"
  | "is_unread"
  | "source"
  | "awaiting_approval"
  | "createdAt"
  | "updatedAt"
>;

/** The fields a list row and a synced row share. */
const summaryRecord = (summary: SummaryFields): ConversationRecord => {
  const createdAt = new Date(summary.createdAt ?? 0);
  return {
    id: summary.conversation_id,
    title: summary.description || UNTITLED,
    description: summary.description ?? "",
    starred: summary.starred ?? false,
    isSystemGenerated: summary.is_system_generated ?? false,
    systemPurpose: summary.system_purpose ?? null,
    isUnread: summary.is_unread ?? false,
    source: summary.source ?? undefined,
    awaitingApproval: summary.awaiting_approval,
    createdAt,
    updatedAt: summary.updatedAt ? new Date(summary.updatedAt) : createdAt,
  };
};

/** A list row as the device holds it, keeping what only a sync carries (its files, its todo). */
export const listedRecord = (
  summary: ConversationSummary,
  known: ConversationRecord | undefined,
): ConversationRecord => ({
  ...known,
  ...summaryRecord(summary),
  userId: summary.user_id,
});

/** A synced row as the device holds it. */
export const syncedRecord = (
  row: ConversationSyncRow,
  artifacts: SessionFile[],
): ConversationRecord => ({
  ...summaryRecord(row),
  todoId: row.todo_id ?? null,
  listed: row.listed,
  artifacts,
});

/** The server's file registry for a conversation, as its messages look files up. */
export const registryFiles = (
  entries: readonly ArtifactRegistryEntry[],
  conversationId: string,
): SessionFile[] =>
  entries.map((entry) => ({
    session_id: conversationId,
    path: entry.path,
    size_bytes: entry.size_bytes ?? 0,
    mtime: entry.mtime ?? undefined,
    content_type: entry.content_type,
    body: entry.body,
  }));
