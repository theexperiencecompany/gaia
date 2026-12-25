/**
 * Telegram bot adapter for GAIA.
 *
 * Extends {@link BaseBotAdapter} to wire unified commands and events
 * to the grammY framework. Handles Telegram-specific concerns:
 *
 * - **Bot commands** via `bot.command()` with grammY's context
 * - **Rich messages** rendered as markdown (Telegram has no native embed)
 * - **Typing indicator** via `replyWithChatAction("typing")` with 5s refresh
 * - **Private DMs** via `message:text` handler (private chat filter)
 * - **Group @mentions** via `message:text` handler (mentions `@botUsername`)
 * - **Long polling** for message delivery
 *
 * New features gained from the unified command system:
 * - `/help` with rich content (replaces basic `/start` text)
 * - `/settings` command (previously missing)
 * - `/workflow create` subcommand (previously missing)
 * - Group @mention handling (previously missing)
 * - Typing indicator during streaming (previously missing)
 *
 * @module
 */

import {
  type ActiveBotConversation,
  BaseBotAdapter,
  type BotCommand,
  type BotFileData,
  buildAuthLinkMessage,
  CARD_REPLY_PROMPTS,
  type Card,
  type CardTarget,
  type ConversationSurface,
  createBotLogger,
  decodeCardActionData,
  decodeCardReplyData,
  extractSubcommandArgs,
  friendlyMediaError,
  handleCardTap,
  hashLogIdentifier,
  type IncomingMedia,
  type LivePhotos,
  type OutboundFile,
  type PlatformName,
  REACTION_OUTCOME,
  type ReactionOutcome,
  recordBotFailure,
  redeemLinkCode,
  renderForPlatform,
  retryTransientPlatformCall,
  type SentMessage,
  sanitizeErrorForLog,
  setPlatformConnected,
  withWideEvent,
} from "@gaia/shared/bots";
import { type RunnerHandle, run, sequentialize } from "@grammyjs/runner";
import type { Message, ReactionType } from "@grammyjs/types";
import { Bot, type Context } from "grammy";
import { renderTelegramCard } from "./card";
import {
  deliverTelegramCard,
  handleTelegramWidgetTap,
  type TelegramCardContext,
} from "./card-delivery";
import { editHtml, sendHtml } from "./html";
import { downloadTelegramFile, telegramIncomingMedia } from "./inbound-media";
import { hasTelegramMention, stripTelegramMention } from "./mention";
import {
  sendTelegramFile,
  sendTelegramPhotoUrl,
  telegramLivePhotos,
} from "./outbound-media";
import { widgetQueryOf } from "./widgets/widget-api";

/** Telegram clears the "typing…" chat action after ~5s; refresh on that cadence. */
const TELEGRAM_TYPING_REFRESH_INTERVAL_MS = 5000;

/**
 * Telegram-specific implementation of the GAIA bot adapter.
 *
 * Manages the grammY `Bot` lifecycle and translates between
 * Telegram's command/message APIs and the unified command system.
 */
export class TelegramAdapter extends BaseBotAdapter {
  readonly platform: PlatformName = "telegram";
  protected readonly defaultServerPort = 3202;
  private bot!: Bot;
  /** The running update loop, once long polling has started. */
  private runner: RunnerHandle | undefined;
  private token!: string;
  private botUsername: string | undefined;
  private readonly adapterLogger = createBotLogger("telegram", "adapter");
  protected override readonly livePhotos: LivePhotos = telegramLivePhotos(
    () => this.bot.api,
    this.adapterLogger,
  );

  // ---------------------------------------------------------------------------
  // Lifecycle
  // ---------------------------------------------------------------------------

  /** Creates the grammY Bot, caches bot username, and registers the error handler. */
  protected async initialize(): Promise<void> {
    const token = process.env.TELEGRAM_BOT_TOKEN;
    if (!token) {
      throw new Error("TELEGRAM_BOT_TOKEN is required");
    }
    this.token = token;

    this.bot = new Bot(this.token);
    // The runner handles updates concurrently, so one user's slow turn no longer holds every
    // other user's message; within a chat they still run in arrival order. Installed first,
    // ahead of every handler registered after this.
    this.bot.use(sequentialize((ctx: Context) => ctx.chat?.id.toString()));
    this.registerErrorHandler();
    // Cache the bot username upfront to avoid calling getMe() on every message
    const botInfo = await retryTransientPlatformCall(() =>
      this.bot.api.getMe(),
    );
    this.botUsername = botInfo.username;
  }

  /**
   * Installs grammY's terminal error handler: anything an uncaught middleware
   * throws ends here, recorded as its own failed bot_runtime_error unit of work
   * with the failure's reason and the hashed sender and chat, like Slack's app.error.
   */
  private registerErrorHandler(): void {
    this.bot.catch((err) => this.recordRuntimeError(err.ctx, err.error));
  }

  /** Record a failure of the update ctx carries as a failed bot_runtime_error event. */
  private recordRuntimeError(ctx: Context, error: unknown): Promise<void> {
    return withWideEvent(
      "bot_runtime_error",
      {
        platform: this.platform,
        component: "adapter",
        user_hash: hashLogIdentifier(ctx.from?.id),
        channel_hash: hashLogIdentifier(ctx.chat?.id),
        update_id: ctx.update.update_id,
      },
      async () => {
        recordBotFailure("telegram_runtime_error", error);
      },
    );
  }

  /**
   * Registers unified commands as Telegram bot command handlers.
   *
   * Maps `/start` to the help command, special-cases `/gaia` for streaming,
   * and dispatches all others through the unified command system.
   */
  protected async registerCommands(commands: BotCommand[]): Promise<void> {
    // /start with a deep-link payload is the one-tap linking handoff; bare
    // /start stays the help command.
    this.bot.command("start", async (ctx) => {
      const userId = ctx.from?.id.toString();
      if (!userId) return;

      const target = this.createCtxTarget(ctx, userId);
      const code = (ctx.match || "").trim();
      if (!code) {
        await this.dispatchCommand("help", target);
        return;
      }

      // The redeem delivers GAIA's whole first contact itself: nothing to run
      // afterwards, and a failure has already told the user why.
      await redeemLinkCode(this.gaia, this.platform, userId, code, target, {
        username: ctx.from?.username,
        displayName: ctx.from?.first_name,
      });
    });

    for (const cmd of commands) {
      if (cmd.name === "gaia") {
        this.registerGaiaCommand();
        continue;
      }

      // Skip "help" as a direct command name since we map /start → help
      // But also register /help as its own command
      const commandName = cmd.name;
      this.bot.command(commandName, async (ctx) => {
        const userId = ctx.from?.id.toString();
        if (!userId) return;

        const target = this.createCtxTarget(ctx, userId);
        // ctx.match gives text after the /command prefix (grammY strips it)
        const rawText = ctx.match || "";
        const args = extractSubcommandArgs(commandName, rawText);

        await this.dispatchCommand(
          commandName,
          target,
          args,
          rawText || undefined,
        );
      });
    }

    // Register command list with Telegram so the "/" suggestion menu is populated.
    // /start is added manually since it's a Telegram convention not in allCommands.
    const telegramCommands = [
      { command: "start", description: "Get started with GAIA" },
      ...commands.map((cmd) => ({
        command: cmd.name,
        description: cmd.description,
      })),
    ];
    try {
      await this.bot.api.setMyCommands(telegramCommands);
    } catch (e) {
      this.adapterLogger.error(
        "set_my_commands_failed",
        sanitizeErrorForLog(e),
      );
    }
  }

  /**
   * Registers non-command event listeners.
   *
   * - Private chat messages → authenticated streaming chat (DMs)
   * - Group messages mentioning `@botUsername` → unauthenticated mention chat
   * - Card invoke-button taps (`callback_query`) → the shared card-action path
   */
  protected async registerEvents(): Promise<void> {
    this.bot.on("message:text", async (ctx) => {
      const receivedAt = Date.now();
      if (ctx.message.text.startsWith("/")) return;

      const userId = ctx.from?.id.toString();
      if (!userId) return;

      const isPrivate = ctx.chat.type === "private";
      this.adapterLogger.info("message_received", {
        user_hash: hashLogIdentifier(userId),
        channel_hash: hashLogIdentifier(ctx.chat.id),
        chat_type: ctx.chat.type,
        is_private: isPrivate,
      });

      if (isPrivate) {
        await this.postTelegramMessage(
          ctx,
          userId,
          ctx.message.text,
          receivedAt,
        );
        return;
      }

      // Group @mention handling — uses cached bot username
      if (!this.botUsername) return;
      if (!hasTelegramMention(ctx.message.text, this.botUsername)) return;

      const content = stripTelegramMention(ctx.message.text, this.botUsername);

      if (!content) {
        await ctx.reply("How can I help you?");
        return;
      }

      await this.postTelegramMessage(ctx, userId, content, receivedAt);
    });

    // Inbound media (photos, documents, voice notes, audio, …). Routed through
    // the same shared pipeline WhatsApp uses, so behaviour stays identical.
    this.bot.on(
      [
        "message:photo",
        "message:document",
        "message:voice",
        "message:audio",
        "message:video",
        "message:video_note",
        "message:animation",
        "message:sticker",
      ],
      (ctx) => this.handleTelegramMediaMessage(ctx),
    );

    // A card's reply button ("Suggest changes"): ask, and the answer is an
    // ordinary chat message the agent and the approval resolver already read.
    this.bot.on("callback_query:data", async (ctx, next) => {
      const prompt = decodeCardReplyData(ctx.callbackQuery.data);
      if (!prompt) return next();
      await withWideEvent(
        "card_reply_prompt",
        {
          platform: this.platform,
          component: "adapter",
          user_hash: hashLogIdentifier(ctx.from.id),
          channel_hash: hashLogIdentifier(ctx.chat?.id),
        },
        async () => {
          await ctx.answerCallbackQuery();
          await ctx.reply(CARD_REPLY_PROMPTS[prompt], {
            reply_markup: { force_reply: true },
          });
        },
      );
    });

    // A card's invoke button: perform it, then re-render the card.
    this.bot.on("callback_query:data", async (ctx) => {
      const actionId = decodeCardActionData(ctx.callbackQuery.data);
      if (!actionId) return;
      await handleCardTap({
        gaia: this.gaia,
        user: {
          platform: this.platform,
          platformUserId: ctx.from.id.toString(),
        },
        actionId,
        show: async (result) => {
          await ctx.answerCallbackQuery({ text: result.message });
          const message = ctx.callbackQuery.message;
          // No message: an inline-mode button, not a card this bot sent.
          if (!result.card || !message) return;
          await ctx.editMessageText(renderTelegramCard(result.card));
        },
      });
    });

    // A tap inside a card widget (Bot API 10.4 `widget_query`).
    this.bot.use(async (ctx, next) => {
      const query = widgetQueryOf(ctx);
      if (!query) return next();
      await handleTelegramWidgetTap(this.cardContext(), query);
    });
  }

  /** Starts long polling through the grammY runner, retrying after 35 s on 409 Conflict. */
  protected async start(): Promise<void> {
    // Remove any webhook that may have been set during development.
    // A webhook prevents long polling and immediately returns 409.
    try {
      await this.bot.api.deleteWebhook({ drop_pending_updates: true });
    } catch (e) {
      this.adapterLogger.warn("delete_webhook_failed", sanitizeErrorForLog(e));
    }

    const runBot = async (retryDelayMs = 0): Promise<void> => {
      if (retryDelayMs > 0) {
        this.adapterLogger.info("long_poll_retry_waiting", {
          delay_ms: retryDelayMs,
        });
        await new Promise<void>((r) => setTimeout(r, retryDelayMs));
      }
      // `silent` keeps transient getUpdates failures out of raw stderr; the runner
      // retries them, and a 401/409 still ends the task. An explicit empty
      // `allowed_updates` is Telegram's default set, which includes widget_query.
      this.runner = run(this.bot, {
        runner: { silent: true, fetch: { allowed_updates: [] } },
      });
      this.adapterLogger.info("long_polling_started");
      setPlatformConnected(this.platform, true);
      try {
        await this.runner.task();
      } finally {
        setPlatformConnected(this.platform, false);
      }
    };

    const startWithRetry = (retryDelayMs = 0): void => {
      runBot(retryDelayMs).catch((err: unknown) => {
        const code = (err as { error_code?: number })?.error_code;
        if (code === 409) {
          // Another getUpdates session is still active (e.g. previous container
          // was SIGKILL'd before graceful shutdown). Wait 35 s for it to expire.
          this.adapterLogger.warn("long_poll_conflict_retrying", {
            wait_ms: 35_000,
          });
          startWithRetry(35_000);
        } else {
          this.adapterLogger.error("long_poll_fatal", undefined, err);
          void this.shutdown("long_poll_fatal")
            .catch((shutdownErr) =>
              this.adapterLogger.error(
                "shutdown_failed",
                undefined,
                shutdownErr,
              ),
            )
            .finally(() => process.exit(1));
        }
      });
    };

    startWithRetry();
  }

  /**
   * Stops fetching updates. The runner's promise settles once polling ends, not once the
   * updates already being handled finish, so a turn in flight at shutdown is cut short.
   */
  protected async stop(): Promise<void> {
    await this.runner?.stop();
  }

  // ---------------------------------------------------------------------------
  // Send helpers — Telegram HTML with a plain-text fallback
  // ---------------------------------------------------------------------------

  private cardContext(): TelegramCardContext {
    return {
      bot: this.bot,
      gaia: this.gaia,
      platform: this.platform,
      logger: this.adapterLogger,
      sendHtmlText: (chatId, html) =>
        sendHtml(
          (t, opts) => this.bot.api.sendMessage(chatId, t, opts),
          html,
          this.adapterLogger,
        ),
    };
  }

  private deliverCardTo(
    chatId: number | string,
    card: Card,
    privateChat: boolean,
  ): Promise<Pick<Message, "message_id">> {
    return deliverTelegramCard(this.cardContext(), chatId, card, privateChat);
  }

  protected async deliverOutbound(
    destinationId: string,
    text: string,
    _isChannel: boolean,
  ): Promise<void> {
    // grammY accepts a string chat_id, avoiding the NaN Number() would produce for
    // a non-numeric destination. A Telegram chat_id is polymorphic — group/supergroup
    // ids already route correctly, so _isChannel needs no branch here.
    await sendHtml(
      (t, opts) => this.bot.api.sendMessage(destinationId, t, opts),
      text,
      this.adapterLogger,
    );
  }

  protected override async deliverOutboundCard(
    destinationId: string,
    card: Card,
    isChannel: boolean,
  ): Promise<void> {
    // A Telegram DM's chat id is the user's id, so a non-channel delivery is a private chat.
    await this.deliverCardTo(destinationId, card, !isChannel);
  }

  protected override async reactToMessage(
    destinationId: string,
    platformMessageId: string,
    emoji: string,
    _isChannel: boolean,
    _replaces: string | null,
  ): Promise<ReactionOutcome> {
    // Setting the bot's reaction list replaces its last reaction. Only a fixed emoji set, without
    // U+FE0F ("❤" not "❤️"), is accepted; anything else 400s into the catch below.
    const allowed = emoji.replaceAll("\uFE0F", "") as Extract<
      ReactionType,
      { type: "emoji" }
    >["emoji"];
    try {
      await this.bot.api.setMessageReaction(
        destinationId,
        Number(platformMessageId),
        [{ type: "emoji", emoji: allowed }],
      );
      return REACTION_OUTCOME.ATTACHED;
    } catch (err) {
      this.adapterLogger.warn("outbound_reaction_attach_failed", {
        ...sanitizeErrorForLog(err),
      });
      return REACTION_OUTCOME.ATTACH_FAILED;
    }
  }

  /**
   * Uploads an agent-generated file artifact as a photo or a document. The chat id
   * is polymorphic (a user's or a group's), so `isChannel` does not change the address.
   */
  protected override sendOutboundFile(
    destinationId: string,
    file: OutboundFile,
  ): Promise<void> {
    return sendTelegramFile(
      this.bot.api,
      destinationId,
      file,
      this.adapterLogger,
    );
  }

  /** Hands Telegram the photo's URL; see {@link sendTelegramPhotoUrl}. */
  protected override sendPhotoFromUrl(
    destinationId: string,
    url: string,
    caption: string,
  ): Promise<boolean> {
    return sendTelegramPhotoUrl(
      this.bot.api,
      destinationId,
      url,
      caption,
      this.adapterLogger,
    );
  }

  // ---------------------------------------------------------------------------
  // Gaia chat
  // ---------------------------------------------------------------------------

  /**
   * Registers the `/gaia` command with Telegram-specific streaming.
   */
  private registerGaiaCommand(): void {
    this.bot.command("gaia", async (ctx) => {
      const receivedAt = Date.now();
      const message = ctx.match;
      const userId = ctx.from?.id.toString();

      if (!userId) return;

      if (!message) {
        await ctx.reply("Usage: /gaia <your message>");
        return;
      }

      await this.postTelegramMessage(ctx, userId, message, receivedAt);
    });
  }

  /**
   * Posts a `/gaia` message, DM or @mention and follows its conversation in this
   * chat. Returns once the message is accepted, so the next one is never held.
   */
  private async postTelegramMessage(
    ctx: Context,
    userId: string,
    message: string,
    receivedAt: number,
    attachments: BotFileData[] = [],
  ): Promise<void> {
    const chatId = ctx.chat?.id;
    if (!chatId) return;
    const isGroup = ctx.chat?.type !== "private";

    await this.postAndFollow(
      {
        message,
        platform: "telegram",
        platformUserId: userId,
        channelId: chatId.toString(),
        isDm: !isGroup,
        platformMessageId: ctx.msg?.message_id?.toString(),
        receivedAt,
        ...(attachments.length > 0
          ? {
              fileIds: attachments.map((a) => a.fileId),
              fileData: attachments,
            }
          : {}),
      },
      this.conversationSurface(chatId, isGroup),
      (authUrl) => this.sendAuthLink(chatId, userId, isGroup, authUrl),
    );
  }

  protected async resumeSurface({
    platform_user_id: userId,
    channel_id: channelId,
    is_dm: isDm,
  }: ActiveBotConversation): Promise<ConversationSurface> {
    // A private chat's id is the user's id, so a DM session needs no channel id.
    return this.conversationSurface(Number(channelId ?? userId), !isDm);
  }

  /** The chat a conversation follows into: native replies, reactions and the typing action. */
  private conversationSurface(
    chatId: number,
    isGroup: boolean,
  ): ConversationSurface {
    const logEditFailure =
      (messageId: number) =>
      (e: unknown): void =>
        this.adapterLogger.error(
          "edit_message_text_failed",
          { channel_hash: hashLogIdentifier(chatId), message_id: messageId },
          e,
        );
    const bubble = (messageId: number) => ({
      id: String(messageId),
      edit: (updated: string) =>
        editHtml(
          (t, opts) => this.bot.api.editMessageText(chatId, messageId, t, opts),
          updated,
          logEditFailure(messageId),
          this.adapterLogger,
        ),
    });
    return {
      send: async (text, replyTo) => {
        const quote = replyTo
          ? {
              reply_parameters: {
                message_id: Number(replyTo),
                allow_sending_without_reply: true,
              },
            }
          : {};
        const sent = await sendHtml(
          (t, opts) =>
            this.bot.api.sendMessage(chatId, t, { ...opts, ...quote }),
          text,
          this.adapterLogger,
        );
        return bubble(sent.message_id);
      },
      sendCard: async (card: Card) => {
        await this.deliverCardTo(chatId, card, !isGroup);
      },
      reopen: (platformMessageId) => {
        const messageId = Number(platformMessageId);
        return {
          ...bubble(messageId),
          delete: async () => {
            await this.bot.api.deleteMessage(chatId, messageId);
          },
        };
      },
      react: (platformMessageId, emoji, replaces) =>
        this.reactToMessage(
          chatId.toString(),
          platformMessageId,
          emoji,
          isGroup,
          replaces,
        ),
      startTyping: () =>
        this.startTypingIndicator(
          () => this.bot.api.sendChatAction(chatId, "typing"),
          TELEGRAM_TYPING_REFRESH_INTERVAL_MS,
        ),
    };
  }

  /**
   * Sends the account-link prompt: in the chat for a DM, by DM for a group so the
   * link stays private, with a note in the group when Telegram refuses the DM.
   */
  private async sendAuthLink(
    chatId: number,
    userId: string,
    isGroup: boolean,
    authUrl: string,
  ): Promise<void> {
    // Same HTML pipeline as every other send, so the prompt renders like the /auth command.
    const authHtml = renderForPlatform(
      buildAuthLinkMessage(authUrl),
      "telegram",
    );
    if (!isGroup) {
      await sendHtml(
        (t, opts) => this.bot.api.sendMessage(chatId, t, opts),
        authHtml,
        this.adapterLogger,
      );
      return;
    }
    try {
      await sendHtml(
        (t, opts) => this.bot.api.sendMessage(Number(userId), t, opts),
        authHtml,
        this.adapterLogger,
      );
      await this.bot.api.sendMessage(
        chatId,
        "I sent you a DM with the authentication link.",
      );
    } catch (e) {
      this.adapterLogger.error(
        "auth_message_failed",
        {
          channel_hash: hashLogIdentifier(chatId),
          user_hash: hashLogIdentifier(userId),
        },
        e,
      );
      const fallback = this.botUsername
        ? `I couldn't send you a DM. Your privacy settings may be blocking bot messages.\n\nPlease message me directly at @${this.botUsername} and use /auth to link your account.`
        : `I couldn't send you a DM. Your privacy settings may be blocking bot messages.\n\nPlease message me directly and use /auth to link your account.`;
      await this.bot.api.sendMessage(chatId, fallback);
    }
  }

  // ---------------------------------------------------------------------------
  // Media handling
  // ---------------------------------------------------------------------------

  /**
   * Routes an inbound media message through the shared media pipeline.
   *
   * Platform-specific concerns only: mention gating (private chats are handled
   * directly; groups require a caption @mention, mirroring the text path) and
   * mapping the grammY message onto {@link IncomingMedia}. The transcribe vs
   * upload vs reject decision lives in {@link processBotMedia} so Telegram and
   * WhatsApp stay byte-for-byte consistent.
   */
  private async handleTelegramMediaMessage(ctx: Context): Promise<void> {
    const receivedAt = Date.now();
    const userId = ctx.from?.id.toString();
    const msg = ctx.message;
    if (!userId || !msg) return;

    const incoming = telegramIncomingMedia(
      msg,
      ctx.chat?.type === "private",
      this.botUsername,
    );
    if (!incoming) return;

    await this.handleTelegramMedia(
      ctx,
      userId,
      incoming.media,
      incoming.fileId,
      receivedAt,
    );
  }

  /** Downloads, routes, and replies for a single inbound media message. */
  private async handleTelegramMedia(
    ctx: Context,
    userId: string,
    media: IncomingMedia,
    fileId: string,
    receivedAt: number,
  ): Promise<void> {
    const chatId = ctx.chat?.id;
    if (!chatId) return;

    try {
      await ctx.api.sendChatAction(chatId, "typing");
    } catch {
      /* typing action is best-effort */
    }

    try {
      const outcome = await this.resolveIncomingMedia(
        [
          {
            media,
            download: (maxBytes) =>
              downloadTelegramFile(this.bot.api, this.token, fileId, maxBytes),
          },
        ],
        userId,
        chatId.toString(),
      );
      if (outcome.notice) await ctx.reply(outcome.notice);
      if (outcome.text || outcome.attachments.length > 0) {
        await this.postTelegramMessage(
          ctx,
          userId,
          outcome.text,
          receivedAt,
          outcome.attachments,
        );
      }
    } catch (err) {
      this.adapterLogger.error(
        "media_message_failed",
        { channel_hash: hashLogIdentifier(chatId), media_kind: media.kind },
        err,
      );
      try {
        await ctx.reply(
          friendlyMediaError(media.kind, err, this.gaia.getPricingUrl()),
        );
      } catch {
        /* the error notice itself failing is not actionable */
      }
    }
  }

  // ---------------------------------------------------------------------------
  // Message target factory
  // ---------------------------------------------------------------------------

  /**
   * Creates a {@link CardTarget} from a Telegram context.
   *
   * Captures the chat ID and API reference as plain values so the target
   * remains valid after the grammY context's lifecycle ends.
   *
   * @param ctx - The grammY context.
   * @param userId - The Telegram user ID as a string.
   */
  private createCtxTarget(ctx: Context, userId: string): CardTarget {
    const chatId = ctx.chat?.id;
    const api = ctx.api;
    const isGroup = ctx.chat?.type !== "private";

    const displayName =
      [ctx.from?.first_name, ctx.from?.last_name].filter(Boolean).join(" ") ||
      undefined;
    const profile =
      ctx.from?.username || displayName
        ? { username: ctx.from?.username, displayName }
        : undefined;

    // Builds the SentMessage handle returned by send/sendEphemeral/sendCard:
    // the message id plus an HTML-aware edit closure bound to the chat it
    // landed in. Shared so the three senders don't each repeat it.
    const buildSent = (targetChat: number, messageId: number): SentMessage => ({
      id: messageId.toString(),
      edit: (t: string) =>
        editHtml(
          (edited, opts) =>
            api.editMessageText(targetChat, messageId, edited, opts),
          renderForPlatform(t, "telegram"),
          (e) =>
            this.adapterLogger.error(
              "edit_message_text_failed",
              {
                channel_hash: hashLogIdentifier(targetChat),
                message_id: messageId,
              },
              e,
            ),
          this.adapterLogger,
        ),
    });

    return {
      platform: "telegram",
      userId,
      channelId: chatId?.toString(),
      isDm: !isGroup,
      profile,

      send: async (text: string): Promise<SentMessage> => {
        if (!chatId) throw new Error("No chat ID");
        const msg = await sendHtml(
          (t, opts) => api.sendMessage(chatId, t, opts),
          renderForPlatform(text, "telegram"),
          this.adapterLogger,
        );
        return buildSent(chatId, msg.message_id);
      },

      sendEphemeral: async (text: string): Promise<SentMessage> => {
        if (!chatId) throw new Error("No chat ID");
        // In groups, DM the user for privacy; in private chats, send normally
        const targetChat = isGroup ? Number(userId) : chatId;
        const msg = await sendHtml(
          (t, opts) => api.sendMessage(targetChat, t, opts),
          renderForPlatform(text, "telegram"),
          this.adapterLogger,
        );
        if (isGroup) {
          await api.sendMessage(chatId, "I sent you a DM with the details.");
        }
        return buildSent(targetChat, msg.message_id);
      },

      sendCard: async (card: Card): Promise<SentMessage> => {
        if (!chatId) throw new Error("No chat ID");
        // In groups, DM the card for privacy; in private chats, send normally
        const targetChat = isGroup ? Number(userId) : chatId;
        // A group's card goes to the user's DM, so it is always a private chat.
        const msg = await this.deliverCardTo(targetChat, card, true);
        if (isGroup) {
          await api.sendMessage(chatId, "I sent you a DM with the details.");
        }
        return buildSent(targetChat, msg.message_id);
      },

      startTyping: async () => {
        if (!chatId)
          return () => {
            /* no chat to type into */
          };
        return this.startTypingIndicator(
          () => api.sendChatAction(chatId, "typing"),
          TELEGRAM_TYPING_REFRESH_INTERVAL_MS,
        );
      },
    };
  }
}
