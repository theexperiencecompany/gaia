import type {
  BatchSyncResponse,
  ConversationListResponse,
  ConversationSyncItem,
  FileData,
  MessageAccepted,
  RetryMessageRequest,
  SendMessageRequest,
} from "@gaia/shared/api/generated";
import { EVENTS_WIRE } from "@gaia/shared/conversation";
import { api } from "@/lib/api";
import { EventStreamHttpError, readEventStream } from "@/lib/sse-client";

const HTTP_NOT_FOUND = 404;

interface UploadableFile {
  uri: string;
  name: string;
  mimeType: string;
}

export class ConversationNotFoundError extends Error {
  constructor(readonly conversationId: string) {
    super(`Conversation ${conversationId} not found`);
    this.name = "ConversationNotFoundError";
  }
}

export class ConversationEventsRefusedError extends Error {
  constructor(readonly status: number) {
    super(`Conversation events refused with HTTP ${status}`);
    this.name = "ConversationEventsRefusedError";
  }
}

const fetchConversations = (page: number, limit: number) =>
  api.get<ConversationListResponse>(
    `/conversations?page=${page}&limit=${limit}`,
  );

/** Whether the account has any chat at all. */
export const hasChatsQuery = {
  queryKey: ["conversations", "any"],
  queryFn: async () =>
    (await fetchConversations(1, 1)).conversations.length > 0,
};

/** The rows newer than each item's last_updated, and the ids the server no longer has. */
const fetchChanged = (conversations: ConversationSyncItem[]) =>
  api.post<BatchSyncResponse>("/conversations/batch-sync", { conversations });

function sendConversationMessage(
  conversationId: string,
  body: SendMessageRequest,
): Promise<MessageAccepted> {
  return api.post<MessageAccepted>(
    `/conversations/${encodeURIComponent(conversationId)}/messages`,
    body,
  );
}

function retryConversationMessage(
  conversationId: string,
  body: RetryMessageRequest,
): Promise<MessageAccepted> {
  return api.post<MessageAccepted>(
    `/conversations/${encodeURIComponent(conversationId)}/retry`,
    body,
  );
}

const uploadFile = ({ uri, name, mimeType }: UploadableFile) =>
  api.post<FileData>("/upload", undefined, {
    form: { file: { uri, name, type: mimeType } },
  });

const deleteFile = (fileId: string) =>
  api.delete(`/${encodeURIComponent(fileId)}`);

async function stopConversation(conversationId: string): Promise<void> {
  await api.post(`/conversations/${encodeURIComponent(conversationId)}/stop`);
}

/**
 * Follow a conversation's events after `after`, handing each data line over raw;
 * resolves when the stream ends.
 */
async function subscribeToConversationEvents(
  conversationId: string,
  onData: (raw: string) => void,
  signal: AbortSignal,
  after: number | null,
): Promise<void> {
  const endpoint = `/conversations/${encodeURIComponent(conversationId)}/events?wire=${EVENTS_WIRE}`;
  try {
    await readEventStream(endpoint, onData, signal, { after });
  } catch (error) {
    if (error instanceof EventStreamHttpError) {
      if (error.status === HTTP_NOT_FOUND) {
        throw new ConversationNotFoundError(conversationId);
      }
      throw new ConversationEventsRefusedError(error.status);
    }
    throw error;
  }
}

const conversationPath = (id: string, action = "") =>
  `/conversations/${encodeURIComponent(id)}${action}`;

export const chatApi = {
  uploadFile,
  deleteFile,
  fetchConversations,
  fetchChanged,
  sendConversationMessage,
  retryConversationMessage,
  stopConversation,
  subscribeToConversationEvents,
  markRead: (id: string) => api.patch(conversationPath(id, "/read"), {}),
  markUnread: (id: string) => api.patch(conversationPath(id, "/unread"), {}),
  rename: (id: string, description: string) =>
    api.put(conversationPath(id, "/description"), { description }),
  star: (id: string, starred: boolean) =>
    api.put(conversationPath(id, "/star"), { starred }),
  remove: (id: string) => api.delete(conversationPath(id)),
  pin: (id: string, messageId: string, pinned: boolean) =>
    api.put(
      conversationPath(id, `/messages/${encodeURIComponent(messageId)}/pin`),
      { pinned },
    ),
  rate: (messageId: string, isPositive: boolean) =>
    api.post(`/messages/${encodeURIComponent(messageId)}/feedback`, {
      is_positive: isPositive,
    }),
};
