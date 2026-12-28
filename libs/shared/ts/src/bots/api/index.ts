import axios, { type AxiosInstance } from "axios";
import type {
  ActiveBotConversation,
  BotCardActionRequest,
  BotCardActionResult,
  BotCardPrepareRequest,
  BotCardPrepareResponse,
  BotDeliveryRecorded,
  BotDeliveryReport,
  BotMessageAccepted,
  BotSettingsResponse,
  ConversationListResponse,
  ConversationStopResponse,
  CreateWorkflowRequest,
  DeclineLinkCodeResponse,
  DeliveryFailureReport,
  LinkOfferAnswerRequest,
  OfferLinkCodeRequest,
  OfferLinkCodeResponse,
  RedeemLinkCodeResponse,
  ResetSessionResponse,
  TemporaryChat,
  TodoListResponse,
  TodoModel,
  TodoResponse,
  TodoUpdateRequest,
  WorkflowExecutionRequest,
  WorkflowExecutionResponse,
  WorkflowListResponse,
  WorkflowResponse,
  WorkflowWithIntegrations,
} from "../../api/generated";
import type { ConversationFrame } from "../../conversation/types";
import type { CardSourceEntry } from "../cards/registry";
import type {
  AuthStatus,
  BotFileData,
  BotUserContext,
  ChatRequest,
  PlatformName,
} from "../types";
import { getErrorReason, getHttpStatus } from "../utils/logger";
import { isOwnApiUrl } from "../utils/own-api";
import { wideLog } from "../utils/wide-events";
import { readConversationEvents } from "./conversation-events";
import {
  downloadApiBinaryRequest,
  downloadArtifactRequest,
  downloadUrlRequest,
  transcribeAudioRequest,
  uploadFileRequest,
} from "./media";

export class GaiaApiError extends Error {
  status?: number;
  /** The API's error body — a status says what failed, not why. */
  reason: Record<string, unknown>;

  constructor(
    message: string,
    status?: number,
    reason: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "GaiaApiError";
    this.status = status;
    this.reason = reason;
  }
}

/**
 * Client for interacting with the GAIA Backend API.
 *
 * Bot requests are authenticated via:
 * 1. X-Bot-API-Key + X-Bot-Platform + X-Bot-Platform-User-Id headers
 *    (handled by BotAuthMiddleware which sets request.state.user)
 * 2. Optional Authorization: Bearer <jwt> for faster subsequent requests
 *
 * This allows bots to use the same endpoints as the web app.
 */
/** Session token entry with TTL. */
interface TokenEntry {
  token: string;
  expiresAt: number;
}

/**
 * Client-side TTL for cached session tokens.
 * Set to 12 minutes — slightly under the server's 15-minute expiry —
 * so the client proactively evicts tokens before the server rejects them,
 * preventing unnecessary 401 → retry round-trips.
 */
const TOKEN_TTL_MS = 12 * 60 * 1000;

export class GaiaClient {
  private readonly client: AxiosInstance;
  private readonly frontendUrl: string;
  private readonly apiKey: string;
  private readonly sessionTokens: Map<string, TokenEntry> = new Map();

  constructor(baseUrl: string, apiKey: string, frontendUrl: string) {
    this.frontendUrl = frontendUrl;
    this.apiKey = apiKey;
    this.client = axios.create({
      baseURL: baseUrl,
      headers: {
        "Content-Type": "application/json",
      },
    });
  }

  private getSessionKey(ctx: BotUserContext): string {
    return `${ctx.platform}:${ctx.platformUserId}`;
  }

  /**
   * Build headers for authenticated bot requests.
   * Always includes X-Bot-API-Key and platform headers.
   * Optionally includes JWT session token for faster auth.
   */
  private userHeaders(ctx: BotUserContext) {
    const sessionKey = this.getSessionKey(ctx);
    const entry = this.sessionTokens.get(sessionKey);
    const sessionToken =
      entry && entry.expiresAt > Date.now() ? entry.token : undefined;
    if (entry && !sessionToken) this.sessionTokens.delete(sessionKey);

    const headers: Record<string, string> = {
      "X-Bot-API-Key": this.apiKey,
      "X-Bot-Platform": ctx.platform,
      "X-Bot-Platform-User-Id": ctx.platformUserId,
    };

    if (sessionToken) {
      headers.Authorization = `Bearer ${sessionToken}`;
    }

    // Propagate the active wide-event boundary's trace_id so the backend's
    // LoggingMiddleware stamps its request event with the same id (it honours
    // an incoming x-trace-id and echoes it back) — one trace across bot + API.
    const traceId = wideLog.getTraceId();
    if (traceId) {
      headers["x-trace-id"] = traceId;
    }

    return headers;
  }

  private clearSessionToken(ctx: BotUserContext): void {
    const sessionKey = this.getSessionKey(ctx);
    this.sessionTokens.delete(sessionKey);
  }

  private async request<T>(fn: () => Promise<T>): Promise<T> {
    try {
      return await fn();
    } catch (error: unknown) {
      if (error instanceof GaiaApiError) throw error;
      const message = error instanceof Error ? error.message : "Unknown error";
      const status = getHttpStatus(error);
      throw new GaiaApiError(
        `API error: ${status || message}`,
        status,
        getErrorReason(error),
      );
    }
  }

  private async requestWithAuth<T>(
    fn: () => Promise<T>,
    ctx: BotUserContext,
    retried = false,
  ): Promise<T> {
    try {
      return await fn();
    } catch (error: unknown) {
      const status = getHttpStatus(error);

      if (status === 401 && !retried) {
        this.clearSessionToken(ctx);
        return this.requestWithAuth(fn, ctx, true);
      }

      if (error instanceof GaiaApiError) throw error;
      const message = error instanceof Error ? error.message : "Unknown error";
      throw new GaiaApiError(
        `API error: ${status || message}`,
        status,
        getErrorReason(error),
      );
    }
  }

  /**
   * Stores a fresh session token for the user with the client-side TTL.
   */
  private storeSessionToken(ctx: BotUserContext, token: string): void {
    this.sessionTokens.set(this.getSessionKey(ctx), {
      token,
      expiresAt: Date.now() + TOKEN_TTL_MS,
    });
  }

  /**
   * Posts a message into the user's bot session and returns at once with its seq;
   * the reply arrives on the conversation's events stream.
   */
  async postMessage(request: ChatRequest): Promise<BotMessageAccepted> {
    const ctx = {
      platform: request.platform,
      platformUserId: request.platformUserId,
    };
    const accepted = await this.requestWithAuth(async () => {
      const { data } = await this.client.post<BotMessageAccepted>(
        "/api/v1/bot/messages",
        {
          message: request.message,
          platform: request.platform,
          platform_user_id: request.platformUserId,
          channel_id: request.channelId,
          is_dm: request.isDm,
          ...(request.platformMessageId
            ? { platform_message_id: request.platformMessageId }
            : {}),
          ...(request.fileIds && request.fileIds.length > 0
            ? { file_ids: request.fileIds }
            : {}),
          ...(request.fileData && request.fileData.length > 0
            ? { file_data: request.fileData }
            : {}),
        },
        { headers: this.userHeaders(ctx) },
      );
      return data;
    }, ctx);
    this.storeSessionToken(ctx, accepted.session_token);
    return accepted;
  }

  /** One connection to a conversation's events stream: the whole screen, or what changed since log head after. */
  conversationEvents(
    ctx: BotUserContext,
    conversationId: string,
    signal: AbortSignal,
    after: number | null,
  ): AsyncGenerator<ConversationFrame> {
    return readConversationEvents(
      this.client,
      this.userHeaders(ctx),
      conversationId,
      signal,
      after,
    );
  }

  /** The platform's conversations still answering or working, for a restarted bot to follow again. */
  async listActiveConversations(
    platform: string,
  ): Promise<ActiveBotConversation[]> {
    return this.request(async () => {
      const { data } = await this.client.get<ActiveBotConversation[]>(
        "/api/v1/bot/conversations/active",
        {
          params: { platform },
          headers: {
            "X-Bot-API-Key": this.apiKey,
            "X-Bot-Platform": platform,
          },
        },
      );
      return data;
    });
  }

  /** Records how far the platform's follower delivered a conversation, the cursor a restart resumes from. */
  async recordDelivered(
    conversationId: string,
    report: BotDeliveryReport,
  ): Promise<BotDeliveryRecorded> {
    return this.request(async () => {
      const { data } = await this.client.put<BotDeliveryRecorded>(
        `/api/v1/bot/conversations/${conversationId}/delivered`,
        report,
        {
          headers: {
            "X-Bot-API-Key": this.apiKey,
            "X-Bot-Platform": report.platform,
          },
        },
      );
      return data;
    });
  }

  /**
   * Checks if a platform user is linked to a GAIA account.
   */
  async checkAuthStatus(
    platform: string,
    platformUserId: string,
  ): Promise<AuthStatus> {
    return this.request(async () => {
      const { data } = await this.client.get<AuthStatus>(
        `/api/v1/bot/auth-status/${platform}/${platformUserId}`,
        {
          headers: {
            "X-Bot-API-Key": this.apiKey,
            "X-Bot-Platform": platform,
            "X-Bot-Platform-User-Id": platformUserId,
          },
        },
      );
      return data;
    });
  }

  /**
   * Lists the platform_user_ids linked on a platform. Bots use this on startup
   * to pre-warm caches (e.g. Discord DM channels) so cold inbound messages
   * resolve after a restart.
   */
  async listLinkedPlatformUserIds(platform: string): Promise<string[]> {
    return this.request(async () => {
      const { data } = await this.client.get<{ platform_user_ids: string[] }>(
        `/api/v1/bot/linked-users/${platform}`,
        {
          headers: {
            "X-Bot-API-Key": this.apiKey,
            "X-Bot-Platform": platform,
          },
        },
      );
      return data.platform_user_ids ?? [];
    });
  }

  /**
   * Gets user settings including account info, integrations, and selected model.
   */
  async getSettings(
    platform: string,
    platformUserId: string,
  ): Promise<BotSettingsResponse> {
    return this.request(async () => {
      const { data } = await this.client.get<BotSettingsResponse>(
        `/api/v1/bot/settings/${platform}/${platformUserId}`,
        {
          headers: {
            "X-Bot-API-Key": this.apiKey,
            "X-Bot-Platform": platform,
            "X-Bot-Platform-User-Id": platformUserId,
          },
        },
      );
      return data;
    });
  }

  /**
   * Lists all workflows for the authenticated user.
   * Uses the regular /api/v1/workflows endpoint via bot middleware auth.
   */
  async listWorkflows(ctx: BotUserContext): Promise<WorkflowListResponse> {
    return this.requestWithAuth(async () => {
      const { data } = await this.client.get<WorkflowListResponse>(
        "/api/v1/workflows",
        { headers: this.userHeaders(ctx) },
      );
      return data;
    }, ctx);
  }

  /**
   * Creates a new workflow.
   */
  async createWorkflow(
    request: CreateWorkflowRequest,
    ctx: BotUserContext,
  ): Promise<WorkflowWithIntegrations> {
    return this.requestWithAuth(async () => {
      const { data } = await this.client.post<WorkflowResponse>(
        "/api/v1/workflows",
        request,
        { headers: this.userHeaders(ctx) },
      );
      return data.workflow;
    }, ctx);
  }

  /**
   * Gets a specific workflow by ID.
   */
  async getWorkflow(
    workflowId: string,
    ctx: BotUserContext,
  ): Promise<WorkflowWithIntegrations> {
    return this.requestWithAuth(async () => {
      const { data } = await this.client.get<WorkflowResponse>(
        `/api/v1/workflows/${encodeURIComponent(workflowId)}`,
        { headers: this.userHeaders(ctx) },
      );
      return data.workflow;
    }, ctx);
  }

  /**
   * Starts a run of a workflow.
   */
  async executeWorkflow(
    workflowId: string,
    ctx: BotUserContext,
  ): Promise<WorkflowExecutionResponse> {
    return this.requestWithAuth(async () => {
      const body: WorkflowExecutionRequest = {};
      const { data } = await this.client.post<WorkflowExecutionResponse>(
        `/api/v1/workflows/${encodeURIComponent(workflowId)}/execute`,
        body,
        { headers: this.userHeaders(ctx) },
      );
      return data;
    }, ctx);
  }

  /**
   * Deletes a workflow.
   */
  async deleteWorkflow(workflowId: string, ctx: BotUserContext): Promise<void> {
    return this.requestWithAuth(async () => {
      await this.client.delete(
        `/api/v1/workflows/${encodeURIComponent(workflowId)}`,
        {
          headers: this.userHeaders(ctx),
        },
      );
    }, ctx);
  }

  /**
   * Lists todos for the authenticated user.
   * Uses the regular /api/v1/todos endpoint via bot middleware auth.
   */
  async listTodos(
    ctx: BotUserContext,
    params?: {
      completed?: boolean;
      project_id?: string;
    },
  ): Promise<TodoListResponse> {
    return this.requestWithAuth(async () => {
      const queryParams = new URLSearchParams();
      if (params?.completed !== undefined) {
        queryParams.set("completed", String(params.completed));
      }
      if (params?.project_id) {
        queryParams.set("project_id", params.project_id);
      }

      const { data } = await this.client.get<TodoListResponse>(
        `/api/v1/todos?${queryParams.toString()}`,
        { headers: this.userHeaders(ctx) },
      );
      return data;
    }, ctx);
  }

  /**
   * Creates a new todo.
   */
  async createTodo(
    request: TodoModel,
    ctx: BotUserContext,
  ): Promise<TodoResponse> {
    return this.requestWithAuth(async () => {
      const { data } = await this.client.post<TodoResponse>(
        "/api/v1/todos",
        request,
        { headers: this.userHeaders(ctx) },
      );
      return data;
    }, ctx);
  }

  /**
   * Updates a todo.
   */
  async updateTodo(
    todoId: string,
    updates: TodoUpdateRequest,
    ctx: BotUserContext,
  ): Promise<TodoResponse> {
    return this.requestWithAuth(async () => {
      const { data } = await this.client.put<TodoResponse>(
        `/api/v1/todos/${encodeURIComponent(todoId)}`,
        updates,
        { headers: this.userHeaders(ctx) },
      );
      return data;
    }, ctx);
  }

  /**
   * Marks a todo as complete.
   */
  async completeTodo(
    todoId: string,
    ctx: BotUserContext,
  ): Promise<TodoResponse> {
    return this.updateTodo(todoId, { completed: true }, ctx);
  }

  /**
   * Deletes a todo.
   */
  async deleteTodo(todoId: string, ctx: BotUserContext): Promise<void> {
    return this.requestWithAuth(async () => {
      await this.client.delete(`/api/v1/todos/${encodeURIComponent(todoId)}`, {
        headers: this.userHeaders(ctx),
      });
    }, ctx);
  }

  /**
   * Lists conversations for the authenticated user.
   * Uses the regular /api/v1/conversations endpoint via bot middleware auth.
   */
  async listConversations(
    ctx: BotUserContext,
    params?: {
      page?: number;
      limit?: number;
    },
  ): Promise<ConversationListResponse> {
    return this.requestWithAuth(async () => {
      const queryParams = new URLSearchParams();
      queryParams.set("page", String(params?.page || 1));
      queryParams.set("limit", String(params?.limit || 10));

      const { data } = await this.client.get<ConversationListResponse>(
        `/api/v1/conversations?${queryParams.toString()}`,
        { headers: this.userHeaders(ctx) },
      );
      return data;
    }, ctx);
  }

  /** Upgrade/pricing page, surfaced in rate-limit replies for free users. */
  getPricingUrl(): string {
    return `${this.frontendUrl}/pricing`;
  }

  getFrontendUrl(): string {
    return this.frontendUrl;
  }

  /**
   * Resets the bot session, starting a fresh conversation.
   * The previous conversation is preserved in the GAIA web app, unless it was
   * a temporary one, which is deleted.
   */
  async resetSession(
    platform: string,
    platformUserId: string,
    channelId?: string,
    isDm?: boolean,
    temporary?: TemporaryChat,
  ): Promise<ResetSessionResponse> {
    return this.request(async () => {
      const { data } = await this.client.post<ResetSessionResponse>(
        "/api/v1/bot/reset-session",
        {
          platform,
          platform_user_id: platformUserId,
          channel_id: channelId ?? null,
          is_dm: isDm ?? false,
          temporary: temporary ?? null,
        },
        {
          headers: {
            "X-Bot-API-Key": this.apiKey,
            "X-Bot-Platform": platform,
            "X-Bot-Platform-User-Id": platformUserId,
          },
        },
      );
      return data;
    });
  }

  /**
   * Stops everything the chat's conversation is running (its reply, background
   * work, approvals, browser task), keeping the session.
   */
  async stopConversation(
    platform: string,
    platformUserId: string,
    channelId?: string,
    isDm?: boolean,
  ): Promise<ConversationStopResponse> {
    return this.request(async () => {
      const { data } = await this.client.post<ConversationStopResponse>(
        "/api/v1/bot/stop",
        {
          platform,
          platform_user_id: platformUserId,
          channel_id: channelId ?? null,
          is_dm: isDm ?? false,
        },
        {
          headers: {
            "X-Bot-API-Key": this.apiKey,
            "X-Bot-Platform": platform,
            "X-Bot-Platform-User-Id": platformUserId,
          },
        },
      );
      return data;
    });
  }

  /**
   * Unlinks a platform account from the GAIA user.
   */
  async unlinkAccount(platform: string, platformUserId: string): Promise<void> {
    return this.request(async () => {
      await this.client.post(
        "/api/v1/bot/unlink",
        {},
        {
          headers: {
            "X-Bot-API-Key": this.apiKey,
            "X-Bot-Platform": platform,
            "X-Bot-Platform-User-Id": platformUserId,
          },
        },
      );
      this.sessionTokens.delete(`${platform}:${platformUserId}`);
    });
  }

  /**
   * Uploads a file to GAIA on behalf of the authenticated bot user. See
   * {@link uploadFileRequest}.
   */
  async uploadFile(
    input: {
      data: Buffer;
      filename: string;
      mimeType: string;
      conversationId?: string;
    },
    ctx: BotUserContext,
  ): Promise<BotFileData> {
    return this.requestWithAuth(
      () => uploadFileRequest(this.client, this.userHeaders(ctx), input),
      ctx,
    );
  }

  /**
   * Downloads a session artifact's bytes on behalf of the authenticated bot
   * user. See {@link downloadArtifactRequest}.
   */
  async downloadArtifact(
    conversationId: string,
    path: string,
    ctx: BotUserContext,
  ): Promise<{ data: Buffer; contentType: string }> {
    return this.requestWithAuth(
      () =>
        downloadArtifactRequest(
          this.client,
          this.userHeaders(ctx),
          conversationId,
          path,
        ),
      ctx,
    );
  }

  /**
   * Downloads an outbound attachment's bytes, choosing the transport by origin.
   *
   * A URL on our own API (a step screenshot at `/api/v1/browser/shots/…`, served by the API
   * where no object store is configured) goes through this authenticated client;
   * anything else is self-authorizing and stays behind the SSRF guard, because a
   * queued URL must not make the bot read internal services.
   */
  async downloadAttachmentUrl(
    url: string,
    ctx: BotUserContext,
  ): Promise<{ data: Buffer; contentType: string }> {
    if (!isOwnApiUrl(this.client.defaults.baseURL, url)) {
      return downloadUrlRequest(url);
    }
    return this.requestWithAuth(
      () => downloadApiBinaryRequest(this.client, this.userHeaders(ctx), url),
      ctx,
    );
  }

  /**
   * Transcribes a short audio clip to text on behalf of the authenticated bot
   * user. See {@link transcribeAudioRequest}.
   */
  async transcribeAudio(
    input: {
      data: Buffer;
      filename: string;
      mimeType: string;
    },
    ctx: BotUserContext,
  ): Promise<string> {
    return this.requestWithAuth(
      () => transcribeAudioRequest(this.client, this.userHeaders(ctx), input),
      ctx,
    );
  }

  /**
   * Creates a secure, time-limited link token for platform account linking.
   * The token is stored in Redis and expires after 10 minutes.
   */
  async createLinkToken(
    platform: string,
    platformUserId: string,
    profile?: { username?: string; displayName?: string },
  ): Promise<{ token: string; authUrl: string }> {
    return this.request(async () => {
      const { data } = await this.client.post(
        "/api/v1/bot/create-link-token",
        {
          platform,
          platform_user_id: platformUserId,
          ...(profile?.username && { username: profile.username }),
          ...(profile?.displayName && { display_name: profile.displayName }),
        },
        {
          headers: {
            "X-Bot-API-Key": this.apiKey,
            "X-Bot-Platform": platform,
            "X-Bot-Platform-User-Id": platformUserId,
          },
        },
      );
      return {
        token: data.token,
        authUrl: data.auth_url,
      };
    });
  }

  /**
   * Reports a message a user should have received and did not, for the
   * delivery-alerts channel. Prefer the fire-and-forget reporter from
   * `createDeliveryFailureReporter`, which never throws into a delivery path.
   */
  async reportDeliveryFailure(report: DeliveryFailureReport): Promise<void> {
    await this.request(async () => {
      const headers: Record<string, string> = {
        "X-Bot-API-Key": this.apiKey,
        "X-Bot-Platform": report.platform,
      };
      const traceId = wideLog.getTraceId();
      if (traceId) headers["x-trace-id"] = traceId;
      await this.client.post("/api/v1/bot/delivery-failures", report, {
        headers,
      });
    });
  }

  /**
   * Performs the operation behind a tapped card button. The API checks the
   * action belongs to this user, runs it once, records the tap in the
   * conversation, and returns the outcome with a user-facing message.
   */
  /**
   * Prepares a bot card entry on the server (minting short-lived connect links
   * or interactive button action IDs) before the follower renders it.
   */
  async prepareBotCard(
    platform: PlatformName,
    platformUserId: string,
    conversationId: string,
    entry: CardSourceEntry,
  ): Promise<CardSourceEntry> {
    const ctx: BotUserContext = { platform, platformUserId };
    const body: BotCardPrepareRequest = {
      platform,
      platform_user_id: platformUserId,
      conversation_id: conversationId,
      tool_name: entry.tool_name,
      data: (entry.data ?? null) as BotCardPrepareRequest["data"],
    };
    return this.requestWithAuth(async () => {
      const { data } = await this.client.post<BotCardPrepareResponse>(
        "/api/v1/bot/cards/prepare",
        body,
        { headers: this.userHeaders(ctx) },
      );
      return { tool_name: data.tool_name, data: data.data };
    }, ctx);
  }

  async performCardAction(
    platform: PlatformName,
    platformUserId: string,
    actionId: string,
  ): Promise<BotCardActionResult> {
    const ctx: BotUserContext = { platform, platformUserId };
    const body: BotCardActionRequest = {
      platform,
      platform_user_id: platformUserId,
      action_id: actionId,
    };
    return this.requestWithAuth(async () => {
      const { data } = await this.client.post<BotCardActionResult>(
        "/api/v1/bot/card-action",
        body,
        { headers: this.userHeaders(ctx) },
      );
      return data;
    }, ctx);
  }

  /**
   * Presents a one-tap link code the web minted during onboarding — the reverse of
   * {@link createLinkToken}: the code, not this request, decides which GAIA account it names.
   * Links nothing: the API keeps the offer until {@link redeemLinkCode} or {@link declineLinkCode}.
   *
   * @returns the masked email to ask about, or null when this sender is already linked.
   * @throws {@link GaiaApiError} status 400 (expired/used), 409 (handle linked elsewhere), 429 (needs paid plan).
   */
  async offerLinkCode(
    platform: string,
    platformUserId: string,
    code: string,
    profile?: { username?: string; displayName?: string },
    firstMessage?: string,
  ): Promise<OfferLinkCodeResponse> {
    return this.postLinkCode("offer-link-code", {
      platform,
      platform_user_id: platformUserId,
      code,
      ...(profile?.username && { username: profile.username }),
      ...(profile?.displayName && { display_name: profile.displayName }),
      // Absent, not empty: an empty string is "they sent only the code",
      // and a blank turn in the thread is worse than no turn.
      ...(firstMessage && { first_message: firstMessage }),
    });
  }

  /**
   * Accepts the sender's waiting offer. The API delivers GAIA's first contact itself on the
   * outbound queue once linked, and hands the bubbles back only when that failed.
   *
   * @throws {@link GaiaApiError} status 404 when no offer is waiting, else as {@link offerLinkCode}.
   */
  async redeemLinkCode(
    platform: string,
    platformUserId: string,
  ): Promise<RedeemLinkCodeResponse> {
    return this.postLinkCode("redeem-link-code", {
      platform,
      platform_user_id: platformUserId,
    });
  }

  /** Drops the sender's waiting offer; `declined` is false when there was none. */
  async declineLinkCode(
    platform: string,
    platformUserId: string,
  ): Promise<DeclineLinkCodeResponse> {
    return this.postLinkCode("decline-link-code", {
      platform,
      platform_user_id: platformUserId,
    });
  }

  /** Posts one link-code step as the platform account it is about. */
  private async postLinkCode<T>(
    route: "offer-link-code" | "redeem-link-code" | "decline-link-code",
    body: LinkOfferAnswerRequest & Partial<OfferLinkCodeRequest>,
  ): Promise<T> {
    return this.request(async () => {
      const { data } = await this.client.post<T>(`/api/v1/bot/${route}`, body, {
        headers: {
          "X-Bot-API-Key": this.apiKey,
          "X-Bot-Platform": body.platform,
          "X-Bot-Platform-User-Id": body.platform_user_id,
        },
      });
      return data;
    });
  }
}
