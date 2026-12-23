import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  createLiveConversationStore,
  type QueuedSend,
  type SavedConversation,
} from "./liveStore";
import { createConversationPersistence } from "./persistence";
import type { ScreenItem } from "./types";

const CHAT = "c1";
const item = { id: "m1", seq: 1, kind: "user", text: "hi" } as ScreenItem;

function device(logs: Map<string, SavedConversation<QueuedSend>>) {
  const store = createLiveConversationStore<QueuedSend>();
  const persistence = createConversationPersistence({
    store,
    read: async (id) => logs.get(id),
    write: async (id, saved) => {
      logs.set(id, saved);
    },
    onError: (error) => {
      throw error;
    },
  });
  return { store, persistence };
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("a conversation kept between sessions", () => {
  it("shows its last screen before the server is asked", async () => {
    const logs = new Map([
      [CHAT, { items: [item], head: 1, olderBefore: null, sends: {} }],
    ]);
    const { store, persistence } = device(logs);

    await persistence.restore(CHAT);

    expect(store.liveConversation(CHAT).view.items).toEqual([item]);
  });

  it("saves a burst of changes once", async () => {
    const logs = new Map<string, SavedConversation<QueuedSend>>();
    const { store, persistence } = device(logs);
    store.useLiveConversationStore
      .getState()
      .restore(CHAT, { items: [item], head: 1, olderBefore: null, sends: {} });

    persistence.persist(CHAT);
    persistence.persist(CHAT);
    expect(logs.size).toBe(0);
    await vi.runAllTimersAsync();

    expect(logs.get(CHAT)?.items).toEqual([item]);
  });

  it("writes nothing after it is cancelled, as when the person signs out", async () => {
    const logs = new Map<string, SavedConversation<QueuedSend>>();
    const { persistence } = device(logs);

    persistence.persist(CHAT);
    persistence.cancel();
    await vi.runAllTimersAsync();

    expect(logs.size).toBe(0);
  });
});
