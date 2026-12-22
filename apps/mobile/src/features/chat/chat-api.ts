import type {
  ApprovalDecisionResponse,
  ConversationEntriesPage,
  ConversationListResponse,
  ConversationSummary,
  LoadedConversation,
  MessageAccepted,
  RetryMessageRequest,
  SendMessageRequest,
} from "@gaia/shared/api/generated";
import type { ApprovalDecisionPayload } from "@gaia/shared/chat";
import {
  type ConversationPage,
  ConversationPageSchema,
  EVENTS_WIRE,
} from "@gaia/shared/conversation";
import { ApiError, api } from "@/lib/api";
import { EventStreamHttpError, readEventStream } from "@/lib/sse-client";
import type { Conversation } from "./types";

const EPOCH_ISO = new Date(0).toISOString();
const HTTP_GONE = 410;
const HTTP_NOT_FOUND = 404;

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

function normalizeConversation(summary: ConversationSummary): Conversation {
  return {
    id: summary.conversation_id,
    title: summary.description?.trim() || "New chat",
    createdAt: summary.createdAt ?? EPOCH_ISO,
    updatedAt: summary.updatedAt ?? summary.createdAt ?? EPOCH_ISO,
    isUnread: summary.is_unread ?? false,
    isStarred: summary.starred ?? false,
    awaitingApproval: summary.awaiting_approval ?? false,
  };
}

export async function fetchConversations(): Promise<Conversation[]> {
  const data = await api.get<ConversationListResponse>(
    "/conversations?page=1&limit=100",
  );
  return (data.conversations ?? []).map(normalizeConversation);
}

export async function fetchConversationPage(
  conversationId: string,
): Promise<ConversationPage> {
  const data = await api.get<LoadedConversation>(
    `/conversations/${encodeURIComponent(conversationId)}`,
  );
  return ConversationPageSchema.parse(data);
}

export async function fetchEntriesBefore(
  conversationId: string,
  beforeSeq: number,
  limit: number,
): Promise<ConversationPage> {
  const data = await api.get<ConversationEntriesPage>(
    `/conversations/${encodeURIComponent(conversationId)}/entries?before_seq=${beforeSeq}&limit=${limit}`,
  );
  return ConversationPageSchema.parse(data);
}

export function sendConversationMessage(
  conversationId: string,
  body: SendMessageRequest,
): Promise<MessageAccepted> {
  return api.post<MessageAccepted>(
    `/conversations/${encodeURIComponent(conversationId)}/messages`,
    body,
  );
}

export function retryConversationMessage(
  conversationId: string,
  body: RetryMessageRequest,
): Promise<MessageAccepted> {
  return api.post<MessageAccepted>(
    `/conversations/${encodeURIComponent(conversationId)}/retry`,
    body,
  );
}

export async function stopConversation(conversationId: string): Promise<void> {
  await api.post(`/conversations/${encodeURIComponent(conversationId)}/stop`);
}

/**
 * Follow a conversation's events after `after`, handing each data line over raw;
 * resolves when the stream ends.
 */
export async function subscribeToConversationEvents(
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

export async function markConversationAsRead(
  conversationId: string,
): Promise<void> {
  try {
    await api.patch(
      `/conversations/${encodeURIComponent(conversationId)}/read`,
      {},
    );
  } catch {
    // Reading a conversation is best-effort.
  }
}

export async function renameConversation(
  conversationId: string,
  title: string,
): Promise<void> {
  await api.put(
    `/conversations/${encodeURIComponent(conversationId)}/description`,
    { description: title },
  );
}

export async function deleteConversation(
  conversationId: string,
): Promise<void> {
  await api.delete(`/conversations/${encodeURIComponent(conversationId)}`);
}

export async function toggleStarConversation(
  conversationId: string,
  starred: boolean,
): Promise<void> {
  await api.put(`/conversations/${encodeURIComponent(conversationId)}/star`, {
    starred,
  });
}

export async function postApprovalDecision(
  approvalId: string,
  decision: ApprovalDecisionPayload,
): Promise<ApprovalDecisionResponse> {
  try {
    return await api.post<ApprovalDecisionResponse>(
      `/approvals/${encodeURIComponent(approvalId)}/decision`,
      decision,
    );
  } catch (error) {
    if (error instanceof ApiError && error.status === HTTP_GONE) {
      return { success: false, reason: "not_found" };
    }
    throw error;
  }
}

export const chatApi = {
  fetchConversations,
  fetchConversationPage,
  fetchEntriesBefore,
  sendConversationMessage,
  retryConversationMessage,
  stopConversation,
  subscribeToConversationEvents,
  markConversationAsRead,
  renameConversation,
  deleteConversation,
  toggleStarConversation,
  postApprovalDecision,
};
