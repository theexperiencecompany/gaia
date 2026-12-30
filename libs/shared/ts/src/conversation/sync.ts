import type {
  BatchSyncResponse,
  ConversationListResponse,
  ConversationSyncItem,
  ConversationSyncRow,
} from "../api/generated";
import { type ConversationPage, ConversationPageSchema } from "./history";
import { listedRecord, registryFiles, syncedRecord } from "./list";
import type {
  ConversationListState,
  ConversationRecord,
  ConversationStorage,
} from "./list.types";

/** Conversations one sync compares: the server's newest page of them. */
const SYNC_WINDOW = 100;
const PAGE_SIZE = 50;
/** A conversation newer than this may not have reached the server's list yet, so its absence means nothing. */
const MIN_AGE_FOR_DELETION_MS = 5 * 60 * 1000;

export interface ConversationSyncPorts<Origin> {
  list: () => ConversationListState;
  storage: ConversationStorage;
  fetchConversations: (
    page: number,
    limit: number,
    origin?: Origin,
  ) => Promise<ConversationListResponse>;
  fetchChanged: (
    items: ConversationSyncItem[],
    origin?: Origin,
  ) => Promise<BatchSyncResponse>;
  markRead: (conversationId: string) => Promise<unknown>;
  /** Whether the user can be looking at this chat now: one in a hidden tab, on a locked phone or left for another screen is not being read. */
  isVisible: (conversationId: string) => boolean;
  /** Take the newest messages of many conversations into the live view, in one write. */
  applyPages: (
    pages: { conversationId: string; page: ConversationPage }[],
  ) => Promise<void> | void;
}

const lastSeen = ({ updatedAt, createdAt }: ConversationRecord): Date =>
  updatedAt || createdAt;

const timeOf = (at: string | null | undefined): number => {
  const time = at ? Date.parse(at) : 0;
  return Number.isNaN(time) ? 0 : time;
};

/** The listed conversations this device has never seen, or holds an older copy of. */
function staleItems(
  local: readonly ConversationRecord[],
  remote: ConversationListResponse["conversations"],
): ConversationSyncItem[] {
  const known = new Map(local.map((record) => [record.id, record]));
  return remote.flatMap((summary): ConversationSyncItem[] => {
    const conversation_id = summary.conversation_id;
    const record = known.get(conversation_id);
    if (!record) return [{ conversation_id, last_updated: undefined }];
    // The approval flag flips without touching updatedAt.
    const isStale =
      summary.awaiting_approval !== record.awaitingApproval ||
      timeOf(summary.updatedAt ?? summary.createdAt) >
        lastSeen(record).getTime();
    return isStale
      ? [{ conversation_id, last_updated: lastSeen(record).toISOString() }]
      : [];
  });
}

/** The conversations the server's list no longer has. An unlisted one is never in it, so says nothing. */
function deletedIds(
  local: readonly ConversationRecord[],
  remote: ConversationListResponse["conversations"],
): string[] {
  const listed = new Set(remote.map((summary) => summary.conversation_id));
  const settledBefore = Date.now() - MIN_AGE_FOR_DELETION_MS;
  // The list is newest first: a full page says nothing about chats created before its last one.
  const coveredFrom =
    remote.length < SYNC_WINDOW
      ? 0
      : Math.min(...remote.map(({ createdAt }) => timeOf(createdAt)));
  return local.flatMap((record) =>
    !listed.has(record.id) &&
    record.listed !== false &&
    record.createdAt.getTime() >= coveredFrom &&
    lastSeen(record).getTime() <= settledBefore
      ? [record.id]
      : [],
  );
}

/** Keeps this device's conversations in step with the server's. */
export function createConversationSync<Origin = undefined>({
  list,
  storage,
  fetchConversations,
  fetchChanged,
  markRead,
  isVisible,
  applyPages,
}: ConversationSyncPorts<Origin>) {
  /** Activity in the conversation on screen is already seen: read it on the server instead of lighting the dot. */
  function readIfViewed(record: ConversationRecord): ConversationRecord {
    if (
      !record.isUnread ||
      list().activeConversationId !== record.id ||
      !isVisible(record.id)
    )
      return record;
    markRead(record.id).catch((error: unknown) =>
      console.error("[conversation] failed to mark as read:", error),
    );
    return { ...record, isUnread: false };
  }

  /** Read the conversation on screen once the user looks at the app again: its news may have come while they did not. */
  async function readOnReturn(): Promise<void> {
    const conversationId = list().activeConversationId;
    if (!conversationId || !isVisible(conversationId)) return;
    const record = await storage.get(conversationId);
    if (!record?.isUnread) return;
    // Saved only once the server has it: a read that failed is tried again on the next return.
    await markRead(conversationId);
    await storage.update(conversationId, { isUnread: false });
  }

  /** Store synced rows and fold their newest messages into the live view, one write per store for all of them. */
  async function applySynced(
    rows: readonly ConversationSyncRow[],
  ): Promise<void> {
    if (rows.length === 0) return;
    const synced = rows.map((row) => ({
      id: row.conversation_id,
      page: ConversationPageSchema.parse(row),
      record: readIfViewed(
        syncedRecord(row, registryFiles(row.artifacts, row.conversation_id)),
      ),
    }));
    list().setConversationArtifacts(
      Object.fromEntries(
        synced.map(({ id, record }) => [id, record.artifacts ?? []]),
      ),
    );
    await Promise.all([
      storage.put(synced.map(({ record }) => record)),
      applyPages(synced.map(({ id, page }) => ({ conversationId: id, page }))),
    ]);
  }

  /** Fetch what changed since each item's last_updated, and drop what the server no longer has. */
  async function syncItems(
    items: ConversationSyncItem[],
    origin?: Origin,
  ): Promise<void> {
    if (items.length === 0) return;
    const { conversations, missing } = await fetchChanged(items, origin);
    if (missing.length > 0) await storage.remove(missing);
    await applySynced(conversations);
  }

  let inflightSyncAll: Promise<void> | null = null;

  /** Bring every conversation up to date with the server's list. */
  async function syncAll(origin?: Origin): Promise<void> {
    if (inflightSyncAll) return inflightSyncAll;
    const run = (async () => {
      const [{ conversations: remote }, local] = await Promise.all([
        fetchConversations(1, SYNC_WINDOW, origin),
        storage.getAll(),
      ]);
      // An unlisted chat's news shows only when it is asked about by id.
      const unlisted = local.flatMap((record) =>
        record.listed === false
          ? [
              {
                conversation_id: record.id,
                last_updated: lastSeen(record).toISOString(),
              },
            ]
          : [],
      );
      if (remote.length === 0 && unlisted.length === 0) return;
      const deleted = deletedIds(local, remote);
      if (deleted.length > 0) await storage.remove(deleted);
      await syncItems([...staleItems(local, remote), ...unlisted], origin);
    })();
    inflightSyncAll = run;
    try {
      await run;
    } finally {
      if (inflightSyncAll === run) inflightSyncAll = null;
    }
  }

  /** Sync the rows a push named: only they changed. */
  async function syncPushed(
    conversationIds: readonly string[],
    origin?: Origin,
  ): Promise<void> {
    const items = await Promise.all(
      conversationIds.map(async (conversation_id) => {
        const record = await storage.get(conversation_id);
        return {
          conversation_id,
          last_updated: record && lastSeen(record).toISOString(),
        };
      }),
    );
    await syncItems(items, origin);
  }

  /**
   * Refresh a conversation as it opens. The server sends its messages only when its copy
   * is newer, so a long chat is downloaded once; a device holding none of them always asks.
   */
  async function syncOpened(conversationId: string): Promise<void> {
    const [record, hasMessages] = await Promise.all([
      storage.get(conversationId),
      storage.hasMessages(conversationId),
    ]);
    const seenAt = hasMessages ? record?.updatedAt : undefined;
    const { conversations } = await fetchChanged([
      {
        conversation_id: conversationId,
        // A row saved by an old build can hold an invalid date, which cannot be serialized.
        last_updated:
          seenAt && !Number.isNaN(seenAt.getTime())
            ? seenAt.toISOString()
            : undefined,
      },
    ]);
    await applySynced(conversations);
  }

  /** Fetch a conversation whole, whatever this device holds of it. */
  async function refetch(conversationId: string): Promise<void> {
    const { conversations } = await fetchChanged([
      { conversation_id: conversationId, last_updated: undefined },
    ]);
    await applySynced(conversations);
  }

  /** Add one page of the server's list, without its messages. */
  async function loadPage(
    page: number,
    limit = PAGE_SIZE,
  ): Promise<{ hasMore: boolean; totalPages: number }> {
    const { conversations, total_pages: totalPages } = await fetchConversations(
      page,
      limit,
    );
    if (conversations.length > 0) {
      const known = new Map(
        list().conversations.map((record) => [record.id, record]),
      );
      await storage.put(
        conversations.map((summary) =>
          listedRecord(summary, known.get(summary.conversation_id)),
        ),
      );
    }
    return { hasMore: page < totalPages, totalPages };
  }

  return {
    syncAll,
    syncPushed,
    syncOpened,
    refetch,
    loadPage,
    applySynced,
    readOnReturn,
  };
}
