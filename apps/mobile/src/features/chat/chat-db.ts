import type {
  ConversationRecord,
  SavedConversation,
} from "@gaia/shared/conversation/live";
import { openDatabaseSync } from "expo-sqlite";
import type { MobileSend } from "./chat-stores";

/** Raise it when a stored shape changes: older rows are dropped and fetched again. */
const SCHEMA_VERSION = 1;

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
  `);
  return database;
}

const db = open();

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
       SELECT json_extract(value, '$.id'), value FROM json_each(?)`,
      JSON.stringify(records),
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
      "INSERT OR REPLACE INTO screens (conversation_id, screen) VALUES (?, ?)",
      conversationId,
      JSON.stringify(screen),
    ),

  clear: () => db.execSync("DELETE FROM conversations; DELETE FROM screens;"),
};
