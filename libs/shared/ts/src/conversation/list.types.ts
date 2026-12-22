import type { ConversationSummary } from "../api/generated";
import type { SessionFile } from "../artifacts/types";

/** A conversation as the chat list holds it. */
export interface ConversationRecord {
  id: string;
  title: string;
  description?: string;
  userId?: string;
  starred?: boolean;
  isSystemGenerated?: boolean;
  systemPurpose?: ConversationSummary["system_purpose"];
  isUnread?: boolean;
  /** Live work here awaits the user's approval: the row lights the approval dot. */
  awaitingApproval: boolean;
  todoId?: string | null;
  source?: NonNullable<ConversationSummary["source"]>;
  /** False when the server's list never shows it (a todo's chat, a bot DM). */
  listed?: boolean;
  /** The files written in it; messages name them by path. */
  artifacts?: SessionFile[];
  createdAt: Date;
  updatedAt: Date;
}

export interface ConversationListState {
  conversations: ConversationRecord[];
  activeConversationId: string | null;
  /** Each conversation's files by path. */
  artifactsByConversation: Record<string, Record<string, SessionFile>>;
  setConversations: (conversations: ConversationRecord[]) => void;
  upsertConversations: (conversations: readonly ConversationRecord[]) => void;
  updateConversation: (
    conversationId: string,
    updates: Partial<ConversationRecord>,
  ) => void;
  removeConversation: (conversationId: string) => void;
  /** Replace the files of the conversations named, in one write. */
  setConversationArtifacts: (
    artifactsByConversation: Readonly<Record<string, SessionFile[]>>,
  ) => void;
  setActiveConversationId: (id: string | null) => void;
}

/** Where a device keeps its conversations: IndexedDB on the web, memory on the phone. */
export interface ConversationStorage {
  getAll: () => Promise<ConversationRecord[]>;
  get: (conversationId: string) => Promise<ConversationRecord | undefined>;
  /** Whether it also holds some of the conversation's messages. */
  hasMessages: (conversationId: string) => Promise<boolean>;
  put: (conversations: ConversationRecord[]) => Promise<unknown>;
  update: (
    conversationId: string,
    updates: Partial<ConversationRecord>,
  ) => Promise<void>;
  /** Forget conversations and their messages. */
  remove: (conversationIds: string[]) => Promise<void>;
}
