import { describe, expect, it } from "vitest";
import { createLiveConversationStore, type QueuedSend } from "./liveStore";
import { insertFrame, userItem } from "./testing";

const CHAT = "chat-1";
const send = (id: string): QueuedSend => ({
  body: { message_id: id, text: id },
  failed: false,
});

describe("taking back a send the server refused", () => {
  it("removes that send and its bubble, and leaves everything else", () => {
    const { useLiveConversationStore, liveConversation } =
      createLiveConversationStore<QueuedSend>();
    const store = useLiveConversationStore.getState();
    store.applyFrames(CHAT, [insertFrame(userItem("earlier", 1, "hello"))]);
    store.queueSend(CHAT, send("refused"));
    store.queueSend(CHAT, send("waiting"));

    store.withdrawSend(CHAT, "refused");

    const { view, sends } = liveConversation(CHAT);
    expect(view.pending.map(({ id }) => id)).toEqual(["waiting"]);
    expect(Object.keys(sends)).toEqual(["waiting"]);
    expect(view.items.map(({ id }) => id)).toEqual(["earlier"]);
  });

  it("changes nothing for a send this device does not hold", () => {
    const { useLiveConversationStore, liveConversation } =
      createLiveConversationStore<QueuedSend>();
    useLiveConversationStore.getState().queueSend(CHAT, send("waiting"));
    const before = liveConversation(CHAT);

    useLiveConversationStore.getState().withdrawSend(CHAT, "unknown");
    useLiveConversationStore.getState().withdrawSend("no-chat", "waiting");

    expect(liveConversation(CHAT)).toBe(before);
    expect(
      useLiveConversationStore.getState().conversations["no-chat"],
    ).toBeUndefined();
  });
});
