import type { ConversationPage } from "./history";
import type {
  createLiveConversationStore,
  QueuedSend,
  SavedConversation,
} from "./liveStore";

const PERSIST_DEBOUNCE_MS = 400;

const NOTHING_SAVED = { items: [], head: 0, olderBefore: null, sends: {} };

interface ConversationPersistencePorts<Send extends QueuedSend> {
  store: Pick<
    ReturnType<typeof createLiveConversationStore<Send>>,
    "useLiveConversationStore" | "liveConversation"
  >;
  /** What the device saved of a conversation's screen, if anything. */
  read: (
    conversationId: string,
  ) => Promise<SavedConversation<Send> | undefined>;
  write: (
    conversationId: string,
    saved: SavedConversation<Send>,
  ) => Promise<unknown>;
  onError: (error: unknown) => void;
}

/** Keeps each conversation's screen on the device, so it shows before the server answers. */
export function createConversationPersistence<Send extends QueuedSend>({
  store: { useLiveConversationStore, liveConversation },
  read,
  write,
  onError,
}: ConversationPersistencePorts<Send>) {
  const timers = new Map<string, ReturnType<typeof setTimeout>>();
  // Raised by cancel, so a read that began before it is not shown after it.
  let generation = 0;

  function persistNow(conversationId: string): void {
    clearTimeout(timers.get(conversationId));
    timers.delete(conversationId);
    const { view, sends, olderBefore } = liveConversation(conversationId);
    write(conversationId, {
      items: [...view.items],
      head: view.screenHead,
      olderBefore,
      sends: { ...sends },
    }).catch(onError);
  }

  /** Save the conversation's screen, head and sends, coalescing bursts of frames. */
  function persist(
    conversationId: string,
    { immediately = false }: { immediately?: boolean } = {},
  ): void {
    if (immediately) {
      persistNow(conversationId);
      return;
    }
    if (timers.has(conversationId)) return;
    timers.set(
      conversationId,
      setTimeout(() => persistNow(conversationId), PERSIST_DEBOUNCE_MS),
    );
  }

  /** Show what the device saved; a conversation already live keeps what it has. */
  async function restore(conversationId: string): Promise<void> {
    if (
      useLiveConversationStore.getState().conversations[conversationId] !==
      undefined
    ) {
      return;
    }
    const begun = generation;
    const saved = (await read(conversationId)) ?? NOTHING_SAVED;
    if (begun !== generation) return;
    useLiveConversationStore.getState().restore(conversationId, saved);
  }

  /** Take pages of the server's screen over what was saved, in one store write, and save the results. */
  async function applyPages(
    pages: readonly { conversationId: string; page: ConversationPage }[],
  ): Promise<void> {
    const begun = generation;
    const saved = await Promise.all(
      pages.map(async ({ conversationId, page }) => ({
        conversationId,
        page,
        saved: (await read(conversationId)) ?? NOTHING_SAVED,
      })),
    );
    if (begun !== generation) return;
    useLiveConversationStore.getState().applyPages(saved);
    for (const { conversationId } of pages) persistNow(conversationId);
  }

  /** Drop every save still waiting and every read under way: what they hold is no longer to be shown. */
  function cancel(): void {
    generation += 1;
    for (const timer of timers.values()) clearTimeout(timer);
    timers.clear();
  }

  return { persist, restore, applyPages, cancel };
}
