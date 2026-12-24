import type {
  ConversationRecord,
  SavedConversation,
} from "@gaia/shared/conversation/live";
import { openDatabaseSync } from "expo-sqlite";
import type { MobileSend } from "./chat-stores";

/**
 * Raise it when a stored shape changes: older rows are dropped and fetched again.
 * 3 dropped the chats of a previous person that a phone could still hold.
 */
const SCHEMA_VERSION = 3;

type SavedChat = SavedConversation<MobileSend>;

function open() {
  const database = openDatabaseSync("chats.db");
  const version = database.getFirstSync<{ user_version: number }>(
    "PRAGMA user_version",
  )?.user_version;
  if (version !== SCHEMA_VERSION)
    database.execSync(`
      DROP TABLE IF EXISTS conversations;
      DROP TABLE IF EXISTS screens;
      PRAGMA user_version = ${SCHEMA_VERSION};
    `);
  database.execSync(`
    PRAGMA journal_mode = WAL;
    CREATE TABLE IF NOT EXISTS conversations (id TEXT PRIMARY KEY, record TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS screens (conversation_id TEXT PRIMARY KEY, screen TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS drafts (conversation_id TEXT PRIMARY KEY, text TEXT NOT NULL, since INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS owner (only_row INTEGER PRIMARY KEY CHECK (only_row = 1), person TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS clears (count INTEGER NOT NULL);
    INSERT INTO clears (count) SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM clears);
  `);
  return database;
}

const db = open();

/** How often the chats were cleared. A save states the count it began at, so one still queued behind a clear saves nothing. */
let clears =
  db.getFirstSync<{ count: number }>("SELECT count FROM clears")?.count ?? 0;
const SINCE_THIS_CLEAR = "(SELECT count FROM clears) = ?";

function parseRecord(json: string): ConversationRecord {
  const record = JSON.parse(json);
  return {
    ...record,
    createdAt: new Date(record.createdAt),
    updatedAt: new Date(record.updatedAt),
  };
}

/** The phone's own copy of the chats: the list, and each chat's last screen. */
export const chatDb = {
  /** Read synchronously, so the first frame already lists the chats. */
  conversations: (): ConversationRecord[] =>
    db
      .getAllSync<{ record: string }>("SELECT record FROM conversations")
      .map(({ record }) => parseRecord(record)),

  // One statement each, so overlapping saves cannot meet inside a transaction.
  saveConversations: (records: readonly ConversationRecord[]) =>
    db.runAsync(
      `INSERT OR REPLACE INTO conversations (id, record)
       SELECT json_extract(value, '$.id'), value FROM json_each(?)
       WHERE ${SINCE_THIS_CLEAR}`,
      JSON.stringify(records),
      clears,
    ),

  removeConversations: async (ids: readonly string[]) => {
    const removed = JSON.stringify(ids);
    await db.runAsync(
      "DELETE FROM conversations WHERE id IN (SELECT value FROM json_each(?))",
      removed,
    );
    await db.runAsync(
      "DELETE FROM screens WHERE conversation_id IN (SELECT value FROM json_each(?))",
      removed,
    );
  },

  screen: async (conversationId: string): Promise<SavedChat | undefined> => {
    const row = await db.getFirstAsync<{ screen: string }>(
      "SELECT screen FROM screens WHERE conversation_id = ?",
      conversationId,
    );
    return row ? JSON.parse(row.screen) : undefined;
  },

  saveScreen: (conversationId: string, screen: SavedChat) =>
    db.runAsync(
      `INSERT OR REPLACE INTO screens (conversation_id, screen)
       SELECT ?, ? WHERE ${SINCE_THIS_CLEAR}`,
      conversationId,
      JSON.stringify(screen),
      clears,
    ),

  /** What was being written, by chat. An older app clears without knowing of these, so only those since the last clear count. */
  drafts: (): Record<string, string> =>
    Object.fromEntries(
      db
        .getAllSync<{ conversation_id: string; text: string }>(
          "SELECT conversation_id, text FROM drafts WHERE since = ?",
          clears,
        )
        .map(({ conversation_id, text }) => [conversation_id, text]),
    ),

  /** Written before it returns: the app may restart for an update right after the last letter. */
  saveDraft: (key: string, text: string) =>
    text
      ? db.runSync(
          `INSERT OR REPLACE INTO drafts (conversation_id, text, since)
           SELECT ?, ?, count FROM clears WHERE count = ?`,
          key,
          text,
          clears,
        )
      : db.runSync("DELETE FROM drafts WHERE conversation_id = ?", key),

  /** Whose all of this is; null when nobody has signed in, or only on an older version. */
  owner: (): string | null =>
    db.getFirstSync<{ person: string }>("SELECT person FROM owner")?.person ??
    null,

  setOwner: (person: string) =>
    db.runSync(
      "INSERT OR REPLACE INTO owner (only_row, person) VALUES (1, ?)",
      person,
    ),

  clear: () => {
    clears += 1;
    db.execSync(
      `UPDATE clears SET count = ${clears}; DELETE FROM conversations; DELETE FROM screens; DELETE FROM drafts; DELETE FROM owner;`,
    );
  },
};
