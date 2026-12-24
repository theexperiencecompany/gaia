/** What the phone keeps when the app is closed: the keychain, small settings and the chat database. */
import { createRequire } from "node:module";
import type { DatabaseSync, SQLInputValue } from "node:sqlite";

// Vite does not know node:sqlite as a built-in yet.
const sqlite: typeof import("node:sqlite") = createRequire(import.meta.url)(
  "node:sqlite",
);

export const keychain = new Map<string, string>();
export const settings = new Map<string, string>();

function openDatabase() {
  const database: DatabaseSync = new sqlite.DatabaseSync(":memory:");
  const first = (sql: string, ...values: SQLInputValue[]) =>
    database.prepare(sql).get(...values) ?? null;
  return {
    execSync: (sql: string) => database.exec(sql),
    getFirstSync: first,
    getFirstAsync: async (sql: string, ...values: SQLInputValue[]) =>
      first(sql, ...values),
    getAllSync: (sql: string) => database.prepare(sql).all(),
    runAsync: async (sql: string, ...values: SQLInputValue[]) =>
      database.prepare(sql).run(...values),
  };
}

export const phoneModules = {
  secureStore: {
    getItemAsync: async (key: string) => keychain.get(key) ?? null,
    setItemAsync: async (key: string, value: string) =>
      void keychain.set(key, value),
    deleteItemAsync: async (key: string) => void keychain.delete(key),
  },
  keyValueStore: {
    default: {
      getItemSync: (key: string) => settings.get(key) ?? null,
      setItemSync: (key: string, value: string) =>
        void settings.set(key, value),
      removeItemSync: (key: string) => settings.delete(key),
    },
  },
  sqlite: { openDatabaseSync: openDatabase },
};
