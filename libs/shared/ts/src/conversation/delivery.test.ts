import { beforeEach, describe, expect, it } from "vitest";
import { ApiError } from "../api/apiError";
import { createConversationDelivery } from "./delivery";
import { CONVERSATION_ID_TAKEN } from "./idTaken";
import { createLiveConversationStore, type QueuedSend } from "./liveStore";
import { insertFrame, replyItem, userItem } from "./testing";

const CHAT = "chat-1";

/** One device: its store, and a server that answers each post when the test says so. */
function device() {
  const store = createLiveConversationStore<QueuedSend>();
  const posts: {
    id: string;
    answer: () => void;
    refuse: (e: Error) => void;
  }[] = [];
  const retries: { conversationId: string; target: string }[] = [];
  const started: string[] = [];
  const abandoned: string[] = [];
  const delivery = createConversationDelivery<QueuedSend>({
    store,
    postSend: (_conversationId, body) =>
      new Promise<void>((resolve, reject) => {
        posts.push({ id: body.message_id, answer: resolve, refuse: reject });
      }),
    postRetry: async (conversationId, { target }) => {
      retries.push({ conversationId, target });
    },
    newId: () => "retry-id",
    wake: () => undefined,
    onSendsChanged: () => undefined,
  });
  const ports = {
    start: () => {
      const conversationId = `new-${started.length + 1}`;
      started.push(conversationId);
      return { conversationId, saved: Promise.resolve() };
    },
    abandon: (conversationId: string) => {
      abandoned.push(conversationId);
    },
  };
  let count = 0;
  const say = (text: string, conversationId: string | null = CHAT) =>
    delivery.send(
      conversationId,
      () => ({
        body: { message_id: `${text}-${++count}`, text },
        failed: false,
      }),
      ports,
    );
  return { ...store, delivery, posts, retries, started, abandoned, say };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

describe("delivering messages", () => {
  let phone: ReturnType<typeof device>;
  beforeEach(() => {
    phone = device();
  });

  it("sends at once after a reset, though a message from before it was never answered", async () => {
    phone.say("one");
    await settle();

    phone.delivery.reset();
    phone.say("two");
    await settle();

    expect(phone.posts.map(({ id }) => id)).toEqual(["one-1", "two-2"]);
  });

  it("holds a second quick message until the server has the first", async () => {
    phone.say("one");
    phone.say("two");
    await settle();
    expect(phone.posts.map(({ id }) => id)).toEqual(["one-1"]);
    expect(phone.liveConversation(CHAT).view.pending).toHaveLength(2);

    phone.posts[0].answer();
    await settle();
    expect(phone.posts.map(({ id }) => id)).toEqual(["one-1", "two-2"]);
  });

  it("sends the next message even when the one before it failed, and resends the failed one unchanged", async () => {
    const first = phone.say("one").delivered;
    phone.say("two");
    await settle();
    phone.posts[0].refuse(new Error("offline"));
    await expect(first).rejects.toThrow("offline");
    await settle();
    expect(phone.liveConversation(CHAT).sends["one-1"]?.failed).toBe(true);
    phone.posts[1].answer();

    void phone.delivery.retry(CHAT, "one-1");
    await settle();
    expect(phone.posts.map(({ id }) => id)).toEqual([
      "one-1",
      "two-2",
      "one-1",
    ]);
    expect(phone.retries).toEqual([]);
  });

  it("starts over under a fresh id when the server says the new one is taken", async () => {
    const { conversationId, delivered } = phone.say("hello", null);
    expect(conversationId).toBe("new-1");
    await settle();
    phone.posts[0].refuse(
      new ApiError("taken", 409, {
        envelope: { message: "taken", code: CONVERSATION_ID_TAKEN },
      }),
    );
    await settle();
    phone.posts[1].answer();
    await delivered;
    expect(phone.abandoned).toEqual(["new-1"]);
    expect(phone.liveConversation("new-2").view.pending).toHaveLength(1);
  });

  it("does not post a message again while it is still being delivered", async () => {
    phone.say("one");
    await settle();
    void phone.delivery.resendOutstanding(CHAT);
    await settle();
    expect(phone.posts).toHaveLength(1);
  });

  it("asks for the message the server names when a failed reply is retried", async () => {
    phone.useLiveConversationStore.getState().applyFrames(CHAT, [
      insertFrame(userItem("first", 1, "hello")),
      insertFrame(userItem("asked", 2, "and then")),
      insertFrame({
        ...replyItem("reply", 3, "hi", "failed"),
        failure: "model_error",
        retry_target: "asked",
      }),
    ]);
    await expect(phone.delivery.retry(CHAT, "reply")).resolves.toBe(true);
    await phone.delivery.retry(CHAT, "first");
    expect(phone.retries.map(({ target }) => target)).toEqual([
      "asked",
      "first",
    ]);
  });

  it("sends nothing for a reply with nothing to retry", async () => {
    phone.useLiveConversationStore
      .getState()
      .applyFrames(CHAT, [
        insertFrame(userItem("asked", 1, "hello")),
        insertFrame(replyItem("reply", 2, "hi", "answered")),
      ]);
    await expect(phone.delivery.retry(CHAT, "reply")).resolves.toBe(false);
    expect(phone.retries).toEqual([]);
    expect(phone.posts).toEqual([]);
  });
});
