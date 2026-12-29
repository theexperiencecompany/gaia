import type {
  PersistedClient,
  Persister,
} from "@tanstack/react-query-persist-client";
import { del, get, set } from "idb-keyval";

export const DEFAULT_PERSIST_THROTTLE_MS = 1500;

/** Fingerprint of persisted queries so non-persisted cache churn never triggers IDB writes. */
function persistedSignature(client: PersistedClient): string {
  const queries = client.clientState.queries;
  if (queries.length === 0) return "";
  let sig = "";
  for (let i = 0; i < queries.length; i++) {
    const q = queries[i];
    sig += `${q.queryHash}:${q.state.dataUpdatedAt};`;
  }
  return sig;
}

/**
 * Creates an IndexedDB persister that degrades to a no-op when IndexedDB
 * can't open — iOS Safari refuses it under private browsing, storage
 * pressure, or a long-standing WebKit bug (`UnknownError: Unable to open
 * database file on disk`). The first failure disables persistence for the
 * session; the query cache still works from memory, only cross-reload restoration is lost.
 */
export function createIDBPersister(
  idbValidKey: IDBValidKey = "reactQuery",
  throttleMs = 0,
): Persister {
  let disabled = false;
  let lastSavedSig: string | null = null;
  let pendingClient: PersistedClient | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let flushListenersBound = false;

  const run = async <T>(
    operation: () => Promise<T>,
  ): Promise<T | undefined> => {
    if (disabled) return undefined;
    try {
      return await operation();
    } catch (error) {
      disabled = true;
      console.error(
        "IndexedDB unavailable — query cache will not persist this session:",
        error,
      );
      return undefined;
    }
  };

  const flush = () => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
    const client = pendingClient;
    if (!client) return;
    pendingClient = null;
    const sig = persistedSignature(client);
    if (sig === lastSavedSig) return;
    lastSavedSig = sig;
    void run(() => set(idbValidKey, client));
  };

  const bindFlushListeners = () => {
    if (flushListenersBound || typeof window === "undefined") return;
    flushListenersBound = true;
    const onHide = () => {
      if (document.visibilityState === "hidden") flush();
    };
    document.addEventListener("visibilitychange", onHide);
    window.addEventListener("pagehide", flush);
  };

  return {
    persistClient: async (client: PersistedClient) => {
      if (disabled) return;
      if (throttleMs <= 0) {
        await run(() => set(idbValidKey, client));
        return;
      }
      const sig = persistedSignature(client);
      if (sig === lastSavedSig && pendingClient === null) return;
      pendingClient = client;
      bindFlushListeners();
      if (timer !== null) return;
      timer = setTimeout(flush, throttleMs);
    },
    restoreClient: async () => {
      const restored = await run(() => get<PersistedClient>(idbValidKey));
      if (restored) {
        lastSavedSig = persistedSignature(restored);
      }
      return restored;
    },
    removeClient: async () => {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
      pendingClient = null;
      lastSavedSig = null;
      await run(() => del(idbValidKey));
    },
  };
}
