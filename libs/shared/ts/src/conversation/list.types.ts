import type { ConversationSummary } from "../api/generated";
import type { SessionFile } from "../artifacts/types";

type CamelCase<S extends string> = S extends `${infer Head}_${infer Tail}`
  ? `${Head}${Capitalize<CamelCase<Tail>>}`
  : S;

/** The server's fields a record keeps unchanged, under their camelCase names. */
type KeptFields<K extends keyof ConversationSummary & string> = {
  [P in K as CamelCase<P>]?: NonNullable<ConversationSummary[P]>;
};

/** A conversation as the chat list holds it. */
export type ConversationRecord = KeptFields<
  | "description"
  | "user_id"
  | "starred"
  | "is_system_generated"
  | "is_unread"
  | "source"
> & {
  id: ConversationSummary["conversation_id"];
  title: string;
  systemPurpose?: ConversationSummary["system_purpose"];
  /** Live work here awaits the user's approval: the row lights the approval dot. */
  awaitingApproval: ConversationSummary["awaiting_approval"];
  todoId?: string | null;
  /** False when the server's list never shows it (a todo's chat, a bot DM). */
  listed?: boolean;
  /** The files written in it; messages name them by path. */
  artifacts?: SessionFile[];
  createdAt: Date;
  updatedAt: Date;
};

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

/** Where a device keeps its conversations: IndexedDB on the web, SQLite on the phone. */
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
