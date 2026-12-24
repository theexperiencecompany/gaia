import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ConversationPage } from "./history";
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

  it("shows nothing it was still reading when it was cancelled, as when someone else signs in", async () => {
    const saved = { items: [item], head: 1, olderBefore: null, sends: {} };
    const { store, persistence } = device(new Map([[CHAT, saved]]));

    const restoring = persistence.restore(CHAT);
    persistence.cancel();
    await restoring;

    expect(store.useLiveConversationStore.getState().conversations).toEqual({});
  });

  it("takes no page of the server's it was still applying when it was cancelled, and saves none", async () => {
    const logs = new Map<string, SavedConversation<QueuedSend>>();
    const { store, persistence } = device(logs);
    const page: ConversationPage = {
      items: [item],
      state: { kind: "state", head: 1, display: "idle", work: [] },
      has_older: false,
      cursor: null,
    };

    const applying = persistence.applyPages([{ conversationId: CHAT, page }]);
    persistence.cancel();
    await applying;
    await vi.runAllTimersAsync();

    expect(store.useLiveConversationStore.getState().conversations).toEqual({});
    expect(logs.size).toBe(0);
  });

  it("goes on working for the next person after it was cancelled", async () => {
    const saved = { items: [item], head: 1, olderBefore: null, sends: {} };
    const { store, persistence } = device(new Map([[CHAT, saved]]));

    persistence.cancel();
    await persistence.restore(CHAT);

    expect(store.liveConversation(CHAT).view.items).toEqual([item]);
  });
});
