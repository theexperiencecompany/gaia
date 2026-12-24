import { isConversationIdTaken } from "./idTaken";
import type { createLiveConversationStore, QueuedSend } from "./liveStore";
import { retryTarget } from "./selectors";

/** What a platform gives the delivery: its store, its transport, and what it saves. */
export interface ConversationDeliveryPorts<Send extends QueuedSend> {
  store: Pick<
    ReturnType<typeof createLiveConversationStore<Send>>,
    "useLiveConversationStore" | "liveConversation"
  >;
  postSend: (conversationId: string, body: Send["body"]) => Promise<unknown>;
  postRetry: (
    conversationId: string,
    body: { message_id: string; target: string },
  ) => Promise<unknown>;
  newId: () => string;
  /** The server took a message: read the conversation's events now. */
  wake: (conversationId: string) => void;
  /** The conversation's sends changed; a platform that keeps them between sessions saves them. */
  onSendsChanged: (conversationId: string) => void;
}

/** How a platform shows a new conversation before its first message is accepted. */
export interface NewConversationPorts {
  /** Mint and show it; saved resolves once this device has stored it. */
  start: () => { conversationId: string; saved: Promise<unknown> };
  /** Forget one whose id the server refused. */
  abandon: (conversationId: string) => Promise<void> | void;
}

/** Puts this device's messages on the server, each conversation's in the order they were sent. */
export function createConversationDelivery<Send extends QueuedSend>({
  store: { useLiveConversationStore, liveConversation },
  postSend,
  postRetry,
  newId,
  wake,
  onSendsChanged,
}: ConversationDeliveryPorts<Send>) {
  /** Each conversation's newest delivery: the server orders messages as they arrive, so the next waits on it. */
  const deliveries = new Map<string, Promise<void>>();
  /** The message ids queued or in flight; a chat opening mid-send must not post them again. */
  const delivering = new Set<string>();

  function afterEarlierDeliveries(
    conversationId: string,
    post: () => Promise<void>,
  ): Promise<void> {
    // An earlier send's failure is its own caller's to handle; this one goes out regardless.
    const delivery = (deliveries.get(conversationId) ?? Promise.resolve()).then(
      post,
      post,
    );
    deliveries.set(conversationId, delivery);
    const forget = () => {
      if (deliveries.get(conversationId) === delivery)
        deliveries.delete(conversationId);
    };
    delivery.then(forget, forget);
    return delivery;
  }

  async function postQueued(
    conversationId: string,
    messageId: string,
  ): Promise<void> {
    const send = liveConversation(conversationId).sends[messageId];
    if (!send)
      throw new Error(`No queued send ${messageId} in ${conversationId}`);
    const { setSendFailed } = useLiveConversationStore.getState();
    setSendFailed(conversationId, messageId, false);
    try {
      await postSend(conversationId, send.body);
    } catch (error) {
      setSendFailed(conversationId, messageId, true);
      onSendsChanged(conversationId);
      throw error;
    }
    wake(conversationId);
  }

  /** POST a queued send; a failure marks its bubble failed, and a retry resends the same request. */
  function deliver(conversationId: string, messageId: string): Promise<void> {
    delivering.add(messageId);
    const delivery = afterEarlierDeliveries(conversationId, () =>
      postQueued(conversationId, messageId),
    );
    const settle = () => delivering.delete(messageId);
    delivery.then(settle, settle);
    return delivery;
  }

  async function queueAndDeliver(
    conversationId: string,
    send: Send,
  ): Promise<void> {
    useLiveConversationStore.getState().queueSend(conversationId, send);
    onSendsChanged(conversationId);
    await deliver(conversationId, send.body.message_id);
  }

  async function sendFirst(
    { conversationId, saved }: ReturnType<NewConversationPorts["start"]>,
    buildSend: () => Send,
    { start, abandon }: NewConversationPorts,
  ): Promise<void> {
    try {
      // Queue before awaiting: the chat is already open, so its next send delivers after this one.
      await Promise.all([saved, queueAndDeliver(conversationId, buildSend())]);
    } catch (error) {
      if (!isConversationIdTaken(error)) throw error;
      await saved;
      await abandon(conversationId);
      const restarted = start();
      await Promise.all([
        restarted.saved,
        queueAndDeliver(restarted.conversationId, buildSend()),
      ]);
    }
  }

  /** Show a message at once and deliver it, into a new conversation when the id is null. */
  function send(
    conversationId: string | null,
    buildSend: () => Send,
    ports: NewConversationPorts,
  ): { conversationId: string; delivered: Promise<void> } {
    if (conversationId)
      return {
        conversationId,
        delivered: queueAndDeliver(conversationId, buildSend()),
      };
    const started = ports.start();
    return {
      conversationId: started.conversationId,
      delivered: sendFirst(started, buildSend, ports),
    };
  }

  /**
   * Retry from a bubble. A send that never landed is resent as it was, so the server's
   * dedup holds; an accepted message is answered again in its place. False when the
   * server names nothing to retry.
   */
  async function retry(
    conversationId: string,
    messageId: string,
  ): Promise<boolean> {
    const { view, sends } = liveConversation(conversationId);
    if (sends[messageId]?.failed) {
      await deliver(conversationId, messageId);
      return true;
    }
    const target = retryTarget(view, messageId);
    if (!target) return false;
    await afterEarlierDeliveries(conversationId, async () => {
      await postRetry(conversationId, { message_id: newId(), target });
      wake(conversationId);
    });
    return true;
  }

  /** Resend what this device queued and never saw accepted, as a reload finds it; failed sends wait for their retry. */
  async function resendOutstanding(conversationId: string): Promise<void> {
    const { view, sends } = liveConversation(conversationId);
    const owed = view.pending.filter(
      ({ id }) => sends[id]?.failed === false && !delivering.has(id),
    );
    await Promise.all(owed.map(({ id }) => deliver(conversationId, id)));
  }

  /** Stop waiting on every message under way: someone else is signed in, and theirs are never answered. */
  function reset(): void {
    deliveries.clear();
    delivering.clear();
  }

  return { send, retry, resendOutstanding, reset };
}
