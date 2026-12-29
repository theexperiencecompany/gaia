/**
 * Abstract base class for all GAIA bot adapters.
 *
 * Implements the adapter pattern: platform-specific bots extend this class
 * and provide implementations for abstract lifecycle methods, while shared
 * logic (command dispatch, streaming chat, context building) lives here.
 *
 * ## Lifecycle
 *
 * ```
 * constructor()          → loadConfig(), create GaiaClient
 *       ↓
 * boot(commands)         → initialize() → registerCommands() → registerEvents() → start()
 *       ↓
 * (running – handling commands and events)
 *       ↓
 * shutdown()             → stop()
 * ```
 *
 * ## Subclass contract
 *
 * Subclasses must implement:
 * - {@link initialize} — create the platform client (Discord `Client`, Slack `App`, etc.)
 * - {@link registerCommands} — wire unified {@link BotCommand} definitions to platform handlers
 * - {@link registerEvents} — register non-command event listeners (mentions, DMs, etc.)
 * - {@link start} — connect to the platform gateway / start polling
 * - {@link stop} — gracefully disconnect
 *
 * Subclasses should use the provided helpers:
 * - {@link dispatchCommand} — look up a unified command by name and execute it
 * - {@link buildContext} — create a {@link CommandContext} for the current platform
 *
 * @module
 */

import {
  Analytics,
  type AnalyticsContext,
  type AnalyticsId,
} from "../../analytics";
import type { ActiveBotConversation } from "../../api/generated";
import { reconnectDelayMs } from "../../retry";
import { GaiaClient } from "../api";
import { renderCardText } from "../cards/render-text";
import type { Card } from "../cards/types";
import { loadConfig } from "../config";
import { STREAMING_DEFAULTS } from "../conversation/delivery-options";
import type {
  AwaitedDecision,
  ConversationSurface,
  FollowSurface,
} from "../conversation/follower.types";
import { ConversationFollowers } from "../conversation/followers";
import {
  createDeliveryFailureReporter,
  DELIVERY_FAILURE_KIND,
  describeErrorForAlert,
  isLostReply,
  type ReportDeliveryFailure,
} from "../delivery-failures";
import type { LinkCodeSender } from "../link-codes.types";
import {
  BOT_OUTCOME,
  type BotOutcome,
  recordInbound,
  setFollowing,
} from "../metrics";
import type {
  BotCommand,
  BotConfig,
  CardTarget,
  ChatRequest,
  CommandContext,
  MessageTarget,
  OutboundNotifications,
  PlatformName,
} from "../types";
import {
  BOT_FAILURE_REASON,
  type BotFailureReason,
  recordBotFailure,
} from "../utils/failure-reasons";
import {
  buildPlanRequiredMessage,
  formatBotError,
  renderForPlatform,
} from "../utils/formatters";
import {
  type BotLogger,
  createBotLogger,
  hashLogIdentifier,
  sanitizeErrorForLog,
} from "../utils/logger";
import type {
  IncomingAttachment,
  MediaBatchOutcome,
} from "../utils/media.types";
import {
  REACTION_OUTCOME,
  type ReactionOutcome,
} from "../utils/reaction-outcome";
import { sleep } from "../utils/timeout";
import { wideLog, withWideEvent } from "../utils/wide-events";
import { ArrivalOrder } from "./arrival-order";
import { BotServer } from "./base-server";
import { recordDeliveryReport } from "./delivery-report";
import { buildFollowSurface } from "./follow-surface";
import { UserIdentities } from "./identity";
import { resolveIncomingMedia } from "./incoming-media";
import type { LivePhotos } from "./live-photo";
import {
  deliverOutboundFile,
  type OutboundDeliveryDeps,
  type OutboundFile,
  type RunUpload,
} from "./outbound-delivery";
import type { OutboundAttachment } from "./outbound-delivery.types";

/** A refusal the user gets a prompt for is the product working, so only a lost reply counts as failed. */
function inboundOutcome(reason: BotFailureReason): BotOutcome {
  return isLostReply(reason) ? BOT_OUTCOME.FAILED : BOT_OUTCOME.OK;
}

/**
 * How long a bot replaced by a newer process waits before it asks for its conversations again:
 * by then a deploy has stopped it, or the newer one died and this one is needed.
 */
const REPLACED_RETRY_MS = 60_000;

/**
 * Abstract base class all platform bot adapters extend, providing shared command dispatch,
 * streaming chat, error handling, and lifecycle management; platform-specific behavior is
 * delegated to abstract methods each adapter implements.
 */
export abstract class BaseBotAdapter {
  /**
   * The platform this adapter serves.
   * Must be set by each concrete subclass (e.g. `"discord"`, `"slack"`, `"telegram"`).
   */
  abstract readonly platform: PlatformName;

  /**
   * Default HTTP server port for this bot.
   * Override in each subclass. Overrideable at runtime via `BOT_SERVER_PORT`.
   */
  protected abstract readonly defaultServerPort: number;

  /**
   * Whether this process follows what the platform's bot owes. Every bot does; the harness
   * sending a second message as the same user mid-run must not, or it takes over the
   * deliveries meant for the process already following.
   */
  protected readonly followsOwed: boolean = true;

  /**
   * Set by a platform that can only message a user freely inside a window
   * (WhatsApp); a follower sends a template outside it.
   */
  protected readonly outboundNotifications?: OutboundNotifications;

  /**
   * Set by a platform that can edit a photo message; a browser run's steps are shown
   * in one, and not at all where this is unset.
   */
  protected readonly livePhotos?: LivePhotos;

  /** GAIA API client shared across all command handlers. */
  protected gaia!: GaiaClient;

  /** Alerts on a message a user should have received and did not. Never throws. */
  protected reportDeliveryFailure!: ReportDeliveryFailure;

  /** Bot configuration loaded from environment variables. */
  protected config!: BotConfig;

  /** Map of registered unified commands, keyed by command name. */
  protected commands: Map<string, BotCommand> = new Map();

  /** Server-side PostHog analytics. No-op when POSTHOG_PROJECT_TOKEN is absent. */
  protected analytics: Analytics = new Analytics(undefined);

  /** Each platform user's distinct_id, link state and welcome, cached for the process. */
  private readonly identities = new UserIdentities(() => ({
    platform: this.platform,
    gaia: this.gaia,
    analytics: this.analytics,
    logger: this.logger,
  }));

  /** Shared structured logger for adapter lifecycle and command execution. */
  protected logger: BotLogger = createBotLogger("shared", "base-adapter");

  private _botServer: BotServer | null = null;
  /**
   * Orders each sender's posts by arrival: adapters whose platform can deliver one
   * user's messages concurrently run each inbound message through arrivals.run.
   */
  protected readonly arrivals = new ArrivalOrder();
  private _followers: ConversationFollowers | null = null;
  /** Called when a batch of conversations is being followed; the first is all this bot owed at boot. */
  protected caughtUp: () => void = () => undefined;
  /** Ends the stream of conversations to follow on shutdown. */
  private readonly followAbort = new AbortController();

  /**
   * Shared HTTP server for this bot process, available during all lifecycle methods. Created in
   * {@link boot} on a per-platform default port (discord 3200, slack 3201, telegram 3202,
   * whatsapp 3203), overridable via `BOT_SERVER_PORT`; includes `GET /health` by default.
   * Subclasses may mount routes via `this.botServer.app` in {@link registerEvents}, before start.
   */
  protected get botServer(): BotServer {
    if (!this._botServer) {
      throw new Error("botServer accessed before boot() — call boot() first");
    }
    return this._botServer;
  }

  // ---------------------------------------------------------------------------
  // Lifecycle — template method pattern
  // ---------------------------------------------------------------------------

  /**
   * Boots the adapter through its full lifecycle (called from each bot's `index.ts`): stores
   * commands, then runs {@link initialize}, {@link registerCommands}, {@link registerEvents},
   * {@link start} in order.
   *
   * Emits one canonical `bot_boot` wide event covering the whole sequence, so a bot that dies
   * during startup says why — with a duration and an outcome — instead of silence.
   */
  // evlog-map-disable-next-line audit -- "token" is the PostHog project token read from config; boot authenticates nobody
  async boot(commands: BotCommand[]): Promise<void> {
    this.logger = createBotLogger(this.platform, "base-adapter");

    await withWideEvent(
      "bot_boot",
      {
        platform: this.platform,
        component: "base-adapter",
        command_count: commands.length,
      },
      async () => {
        this.config = await loadConfig();
        this.gaia = new GaiaClient(
          this.config.gaiaApiUrl,
          this.config.gaiaApiKey,
          this.config.gaiaFrontendUrl,
        );
        this.reportDeliveryFailure = createDeliveryFailureReporter(
          this.gaia,
          this.platform,
        );
        this.analytics = new Analytics(this.config.posthogProjectToken);

        for (const cmd of commands) {
          this.commands.set(cmd.name, cmd);
        }
        // Create the shared HTTP server before registerEvents() so subclasses
        // can mount custom routes (e.g. WhatsApp /webhook) on this.botServer.app.
        const serverPort =
          Number(process.env.BOT_SERVER_PORT) || this.defaultServerPort;
        this._botServer = new BotServer(this.platform, serverPort);
        wideLog.set({ server_port: serverPort });

        let platformStarted = false;
        try {
          await this.initialize();
          await this.registerCommands(commands);
          await this.registerEvents();
          await this.start();
          platformStarted = true;

          // In the background, so a slow API never holds the platform's boot.
          if (this.followsOwed) void this.followOwed();

          // Start the server after registerEvents() so all routes are mounted.
          await this._botServer.start();
        } catch (error) {
          wideLog.set({
            boot_stage: platformStarted ? "serving" : "connecting",
          });
          if (platformStarted) {
            await this.stop().catch(() => undefined);
          }
          this.followAbort.abort();
          await this._botServer?.stop().catch(() => undefined);
          this._botServer = null;
          throw error;
        }
      },
    );
  }

  /**
   * Gracefully shuts down the adapter.
   *
   * Called from the process signal handlers wired by `runBotProcess`, and from
   * any adapter that decides it cannot keep running. Delegates to the
   * platform-specific {@link stop} implementation and emits one canonical
   * `bot_shutdown` wide event naming what triggered it.
   *
   * @param trigger - What asked for the shutdown (`"SIGTERM"`, `"long_poll_fatal"`, …).
   */
  async shutdown(trigger: string): Promise<void> {
    await withWideEvent(
      "bot_shutdown",
      { platform: this.platform, component: "base-adapter", trigger },
      async () => {
        this.followAbort.abort();
        await this._followers?.stopAll();
        await this.stop();
        if (this._botServer) {
          await this._botServer.stop();
          this._botServer = null;
        }
        await this.analytics.shutdown();
      },
    );
  }

  // ---------------------------------------------------------------------------
  // Abstract methods — implemented by each platform adapter
  // ---------------------------------------------------------------------------

  /**
   * Creates and configures the platform-specific client.
   *
   * Called once during {@link boot}, before commands and events are registered.
   * Use this to create the Discord `Client`, Slack `App`, Telegram `Bot`, etc.
   */
  protected abstract initialize(): Promise<void>;

  /**
   * Registers unified command definitions with the platform.
   *
   * Each adapter maps {@link BotCommand} metadata to its platform's
   * command registration API (e.g. Discord slash commands, Slack `app.command()`,
   * Telegram `bot.command()`).
   *
   * @param commands - The unified command definitions to register.
   */
  protected abstract registerCommands(commands: BotCommand[]): Promise<void>;

  /**
   * Registers non-command event listeners (mentions, DMs, errors, etc.).
   *
   * Called after {@link registerCommands} during {@link boot}.
   */
  protected abstract registerEvents(): Promise<void>;

  /**
   * Connects to the platform gateway and begins processing events.
   *
   * Called as the final step of {@link boot}.
   */
  protected abstract start(): Promise<void>;

  /**
   * The chat a restarted bot follows a still-answering conversation into, rebuilt
   * from its session: the DM with platform_user_id, or channel_id.
   */
  protected abstract resumeSurface(
    target: ActiveBotConversation,
  ): Promise<ConversationSurface>;

  /**
   * Gracefully disconnects from the platform.
   *
   * Called by {@link shutdown}. Should clean up connections, intervals, etc.
   */
  protected abstract stop(): Promise<void>;

  /**
   * Sends a single already-rendered message to `destinationId`, called by a
   * conversation follower. The text has already run through
   * `renderForPlatform` — do not convert it again, just hand it to the platform SDK.
   *
   * `isChannel` is true for a channel/group id, false for a user id (DM); platforms that
   * address both identically (Telegram) may ignore it.
   */
  protected abstract deliverOutbound(
    destinationId: string,
    text: string,
    isChannel: boolean,
  ): Promise<void>;

  /**
   * Sends one card to `destinationId`, addressed by `isChannel` like {@link deliverOutbound}.
   * This default sends the card as text; a platform with a native card format overrides it.
   */
  protected async deliverOutboundCard(
    destinationId: string,
    card: Card,
    isChannel: boolean,
  ): Promise<void> {
    await this.deliverOutbound(
      destinationId,
      renderForPlatform(renderCardText(card), this.platform),
      isChannel,
    );
  }

  /**
   * Delivers a file artifact to `destinationId`, addressed by `isChannel` like
   * {@link deliverOutbound}: fetches the bytes under this platform's size cap,
   * then hands them to the platform's {@link sendOutboundFile}.
   */
  protected deliverOutboundFile(
    destinationId: string,
    attachment: OutboundAttachment,
    isChannel: boolean,
    runUpload: RunUpload = (upload) => upload(),
  ): Promise<void> {
    return deliverOutboundFile(
      this.outboundDelivery,
      destinationId,
      attachment,
      isChannel,
      runUpload,
    );
  }

  /** The adapter's sends, read fresh: gaia and analytics are set at boot. */
  private get outboundDelivery(): OutboundDeliveryDeps {
    return {
      platform: this.platform,
      gaia: this.gaia,
      analytics: this.analytics,
      resolveDistinctId: (id) => this.resolveDistinctId(id),
      deliverOutbound: (id, text, isChannel) =>
        this.deliverOutbound(id, text, isChannel),
      sendOutboundFile: (id, file, isChannel) =>
        this.sendOutboundFile(id, file, isChannel),
      sendPhotoFromUrl: (id, url, caption) =>
        this.sendPhotoFromUrl(id, url, caption),
    };
  }

  /**
   * Sends a photo the platform downloads from `url` itself, sparing the bot the
   * download and re-upload; false when it will not, so the bytes go instead. This
   * default is for platforms that take no photo by URL.
   */
  protected sendPhotoFromUrl(
    _destinationId: string,
    _url: string,
    _caption: string,
  ): Promise<boolean> {
    return Promise.resolve(false);
  }

  /** Uploads one fetched artifact through the platform's SDK. */
  protected abstract sendOutboundFile(
    destinationId: string,
    file: OutboundFile,
    isChannel: boolean,
  ): Promise<void>;

  /**
   * Attaches `emoji` natively to an existing platform message in place of
   * `replaces`, GAIA's earlier reaction there; the conversation follower reacts
   * through it. Where a platform keeps one
   * reaction per sender, setting one replaces the other; where reactions add up,
   * the adapter removes `replaces` first. This default is for platforms with no
   * reaction API.
   */
  protected reactToMessage(
    _destinationId: string,
    _platformMessageId: string,
    _emoji: string,
    _isChannel: boolean,
    _replaces: string | null,
  ): Promise<ReactionOutcome> {
    return Promise.resolve(REACTION_OUTCOME.PLATFORM_UNSUPPORTED);
  }

  // ---------------------------------------------------------------------------
  // Shared helpers — used by adapter subclasses
  // ---------------------------------------------------------------------------

  /**
   * Dispatches a command by name via its registered handler, formatting and sending any error
   * back to the user.
   *
   * @param name - Command name, without the leading slash.
   * @param target - The message target replies are sent to.
   * @param args - Parsed arguments keyed by option name.
   * @param rawText - Raw text input, for free-form commands.
   */
  protected async dispatchCommand(
    name: string,
    target: CardTarget,
    args: Record<string, string | number | boolean | undefined> = {},
    rawText?: string,
  ): Promise<void> {
    // A command posts nothing, so the sender's next message need not wait for it.
    this.arrivals.release();
    const distinctId = await this.resolveDistinctId(target.userId);
    const userHash = hashLogIdentifier(target.userId);
    const channelHash = hashLogIdentifier(target.channelId);

    await withWideEvent(
      "command",
      {
        platform: this.platform,
        component: "base-adapter",
        command: name,
        user_hash: userHash,
        channel_hash: channelHash,
      },
      async () => {
        // No identify() — platform-handle PII (username, display_name) is
        // intentionally not shipped to PostHog. Profiles are auto-created from
        // the first capture using the distinctId.

        this.analytics.capture(distinctId, "bot:message_received", {
          interaction_type: "command",
          command: name,
          has_args: Object.keys(args).length > 0,
          has_raw_text: !!rawText,
        });

        if (name === "auth") {
          wideLog.audit("auth_link_requested", { user_hash: userHash });
          this.analytics.capture(distinctId, "bot:auth_initiated", {});
        }

        const command = this.commands.get(name);
        if (!command) {
          wideLog.warning("unknown_command", { command: name });
          recordInbound(this.platform, BOT_OUTCOME.OK);
          await target.sendEphemeral(`Unknown command: /${name}`);
          return;
        }

        const ctx = this.buildContext(
          target.userId,
          target.channelId,
          target.profile,
          target.isDm,
        );

        const startMs = Date.now();
        try {
          await command.execute({
            gaia: this.gaia,
            target,
            ctx,
            args,
            rawText,
          });
          this.analytics.capture(distinctId, "bot:command_executed", {
            command: name,
            duration_ms: Date.now() - startMs,
            success: true,
          });
          recordInbound(this.platform, BOT_OUTCOME.OK);
        } catch (error) {
          const durationMs = Date.now() - startMs;
          const errorType = error instanceof Error ? error.name : "Unknown";
          const reason = recordBotFailure("command_dispatch_failed", error, {
            command: name,
            duration_ms: durationMs,
          });
          recordInbound(this.platform, inboundOutcome(reason));
          if (isLostReply(reason)) {
            this.reportDeliveryFailure({
              kind: DELIVERY_FAILURE_KIND.REPLY_FAILED,
              reason,
              error_message: describeErrorForAlert(error, `/${name}`),
              destination_id: target.userId,
            });
          }
          // Capture only the error class name. Raw messages can contain file
          // paths, request IDs, or upstream-echoed tokens — never ship them.
          this.analytics.capture(distinctId, "bot:command_executed", {
            command: name,
            duration_ms: durationMs,
            success: false,
            error_type: errorType,
          });
          this.analytics.capture(distinctId, "bot:error", {
            context: `command:${name}`,
            error_type: errorType,
          });
          const errMsg = formatBotError(error, this.platform);
          try {
            await target.sendEphemeral(errMsg);
          } catch (sendError) {
            // Target may be expired (e.g. Discord interaction timeout).
            wideLog.warning("error_notice_send_failed", {
              command: name,
              ...sanitizeErrorForLog(sendError),
            });
          }
        }
      },
    );
  }

  /**
   * Builds a {@link CommandContext} for the current platform.
   *
   * Used internally by {@link dispatchCommand} and available to subclasses
   * for building context objects when handling events directly.
   *
   * @param userId - The platform-specific user ID.
   * @param channelId - The channel/conversation ID (optional).
   * @returns A {@link CommandContext} with the adapter's platform set.
   */
  protected buildContext(
    userId: string,
    channelId?: string,
    profile?: { username?: string; displayName?: string },
    isDm?: boolean,
  ): CommandContext {
    return {
      platform: this.platform,
      platformUserId: userId,
      channelId,
      isDm,
      profile,
    };
  }

  /** The PostHog distinct_id for a platform user; see {@link UserIdentities.resolveDistinctId}. */
  protected resolveDistinctId(platformUserId: string): Promise<AnalyticsId> {
    return this.identities.resolveDistinctId(platformUserId);
  }

  /**
   * Posts one inbound chat message and follows its conversation. Returns once the
   * message is accepted; the reply, reactions and late results render through
   * surface in the background, so nothing the user sends next waits on this one.
   */
  protected postAndFollow(
    request: ChatRequest,
    surface: ConversationSurface,
    onAuthError: (authUrl: string) => Promise<void>,
  ): Promise<void> {
    return withWideEvent(
      "chat",
      {
        platform: request.platform,
        component: "base-adapter",
        user_hash: hashLogIdentifier(request.platformUserId),
        // channelId can be a raw PII identifier (a WhatsApp wa_id), so it is hashed too.
        channel_hash: hashLogIdentifier(request.channelId),
        message_length: request.message.length,
        has_files: Boolean(request.fileIds?.length || request.fileData?.length),
      },
      async () => {
        const startMs = Date.now();
        const analytics = this.analyticsFor(request.platformUserId);
        this.identities.captureOnceResolved(analytics, "bot:message_received", {
          interaction_type: "chat",
          message_length: request.message.length,
        });
        let accepted: Awaited<ReturnType<GaiaClient["postMessage"]>>;
        try {
          accepted = await this.arrivals.post(() => {
            if (request.receivedAt !== undefined) {
              wideLog.set({ bot_ingress_ms: Date.now() - request.receivedAt });
            }
            return this.gaia.postMessage(request);
          });
        } catch (error) {
          const reason = recordBotFailure("chat_post_refused", error, {
            context: "chat:post",
          });
          recordInbound(this.platform, inboundOutcome(reason));
          await this.reportPostRefused(
            reason,
            error,
            request,
            surface,
            onAuthError,
          );
          this.identities.captureOnceResolved(analytics, "bot:error", {
            context: "chat:post",
            duration_ms: Date.now() - startMs,
          });
          return;
        }
        recordInbound(this.platform, BOT_OUTCOME.OK);
        wideLog.set({
          conversation_id: accepted.conversation_id,
          seq: accepted.seq,
        });
        this.followers.follow(
          {
            platform: request.platform,
            platformUserId: request.platformUserId,
          },
          accepted.conversation_id,
          accepted.seq,
          {
            delivered_seq: accepted.after_seq,
            partial_reply: accepted.partial_reply ?? null,
            owed_reactions: accepted.owed_reactions ?? [],
          },
          this.followSurface(
            surface,
            request.platformUserId,
            request.isDm || !request.channelId ? null : request.channelId,
          ),
        );
      },
    );
  }

  /**
   * Follows every conversation the server says this bot owes something, then each one as
   * something is logged there. A dropped stream opens again on everything still owed, so
   * nothing is lost while the API or this bot restarts. Runs until shutdown.
   */
  protected async followOwed(): Promise<void> {
    const { signal } = this.followAbort;
    let failures = 0;
    while (!signal.aborted) {
      const replaced = await withWideEvent(
        "conversations_to_follow",
        { platform: this.platform, component: "base-adapter" },
        async () => {
          let woken = 0;
          try {
            const owed = this.gaia.conversationsToFollow(
              this.platform,
              signal,
              () => {
                failures = 0;
                setFollowing(this.platform, true);
              },
            );
            for await (const { conversations } of owed) {
              if (!conversations) return true;
              woken += conversations.length;
              const started = conversations.map((c) => this.followWoken(c));
              void Promise.all(started).then(this.caughtUp);
            }
          } catch (error) {
            if (signal.aborted) return false;
            recordBotFailure("conversations_to_follow_failed", error, {
              failures,
            });
          } finally {
            setFollowing(this.platform, false);
            wideLog.set({ woken });
          }
          return false;
        },
      );
      if (signal.aborted) return;
      await sleep(replaced ? REPLACED_RETRY_MS : reconnectDelayMs(failures));
      failures += 1;
    }
  }

  /** Follows one conversation; one whose chat cannot be opened is reported, and stays owed. */
  private async followWoken(target: ActiveBotConversation): Promise<void> {
    await withWideEvent(
      "conversation_wake",
      {
        platform: this.platform,
        component: "base-adapter",
        conversation_id: target.conversation_id,
      },
      async () => {
        try {
          await this.followTarget(target);
        } catch (error) {
          this.reportDeliveryFailure({
            kind: DELIVERY_FAILURE_KIND.SEND_FAILED,
            reason: recordBotFailure("conversation_wake_failed", error),
            error_message: describeErrorForAlert(error),
            destination_id: target.channel_id ?? target.platform_user_id,
            is_channel: target.channel_id !== null,
          });
        }
      },
    );
  }

  /** Follows a conversation the server listed or woke, after its after_seq, on the chat it lives in. */
  private async followTarget(target: ActiveBotConversation): Promise<void> {
    const surface = await this.resumeSurface(target);
    this.followers.resume(
      { platform: this.platform, platformUserId: target.platform_user_id },
      target.conversation_id,
      {
        delivered_seq: target.after_seq,
        partial_reply: target.partial_reply,
        owed_reactions: target.owed_reactions ?? [],
      },
      this.followSurface(
        surface,
        target.platform_user_id,
        target.is_dm ? null : target.channel_id,
      ),
    );
  }

  /** The adapter's surface as a follower renders to it; see {@link buildFollowSurface}. */
  private followSurface(
    surface: ConversationSurface,
    platformUserId: string,
    channelId: string | null,
  ): FollowSurface {
    return buildFollowSurface(
      {
        delivery: this.outboundDelivery,
        outboundNotifications: this.outboundNotifications,
        livePhotos: this.livePhotos,
        analyticsFor: (id) => this.analyticsFor(id),
      },
      surface,
      platformUserId,
      channelId,
    );
  }

  /** One follower per conversation a message was posted into, reading its events through gaia. */
  private get followers(): ConversationFollowers {
    this._followers ??= new ConversationFollowers(
      (ctx, conversationId, signal, after) =>
        this.gaia.conversationEvents(ctx, conversationId, signal, after),
      STREAMING_DEFAULTS[this.platform],
      (_ctx, conversationId, report) =>
        recordDeliveryReport(this.gaia, this.platform, conversationId, report),
      this.reportDeliveryFailure,
    );
    return this._followers;
  }

  /** Settles once every conversation followed so far is idle with its replies shown. */
  conversationsIdle(): Promise<void> {
    return this.followers.idle();
  }

  /** Settles once every conversation followed is idle or parked on approvals it asked; returns those. */
  conversationsSettled(): Promise<AwaitedDecision[]> {
    return this.followers.settled();
  }

  /** Tells the user why their message was not accepted: the link prompt, the plan prompt, or the error. */
  private async reportPostRefused(
    reason: BotFailureReason,
    error: unknown,
    request: ChatRequest,
    surface: ConversationSurface,
    onAuthError: (authUrl: string) => Promise<void>,
  ): Promise<void> {
    if (reason === BOT_FAILURE_REASON.ACCOUNT_NOT_LINKED) {
      try {
        const { authUrl } = await this.gaia.createLinkToken(
          request.platform,
          request.platformUserId,
        );
        wideLog.audit("auth_link_issued", {
          user_hash: hashLogIdentifier(request.platformUserId),
        });
        await onAuthError(authUrl);
      } catch (error) {
        // The link service is down: tell the user, or the refusal reads as silence.
        wideLog.warning("auth_link_create_failed", {
          ...sanitizeErrorForLog(error),
          user_hash: hashLogIdentifier(request.platformUserId),
        });
        await surface.send(
          renderForPlatform(
            "I couldn't create your sign-in link just now. Try again in a moment.",
            request.platform,
          ),
          null,
        );
      }
      return;
    }
    const text =
      reason === BOT_FAILURE_REASON.PLAN_REQUIRED
        ? buildPlanRequiredMessage(this.gaia.getPricingUrl())
        : formatBotError(error, request.platform);
    if (isLostReply(reason)) {
      this.reportDeliveryFailure({
        kind: DELIVERY_FAILURE_KIND.REPLY_FAILED,
        reason,
        error_message: describeErrorForAlert(error, "chat"),
        destination_id: request.platformUserId,
      });
    }
    await surface.send(renderForPlatform(text, request.platform), null);
  }

  /**
   * The analytics client bound to this user's resolved identity, for handing to
   * shared helpers.
   */
  protected async analyticsFor(
    platformUserId: string,
  ): Promise<AnalyticsContext> {
    return {
      client: this.analytics,
      distinctId: await this.resolveDistinctId(platformUserId),
    };
  }

  /** The person in a chat, as the one-tap linking helpers in link-codes.ts need them. */
  protected linkCodeSender(target: MessageTarget): LinkCodeSender {
    return {
      gaia: this.gaia,
      target,
      linkState: () => this.identities.linkState(target.userId),
      knownLinked: () => this.identities.knownLinked(target.userId),
    };
  }

  /** Whether to greet a user on first contact; see {@link UserIdentities.shouldSendWelcome}. */
  protected shouldSendWelcome(userId: string): Promise<boolean> {
    return this.identities.shouldSendWelcome(userId);
  }

  /**
   * Starts a typing indicator that refreshes until stopped.
   *
   * Platforms expire the "typing…" state after a few seconds, so it must be
   * re-sent periodically during long operations. Adapters supply the
   * platform-specific send call and the refresh cadence; this owns the
   * immediate first send, the interval, swallowing transient send failures,
   * and cleanup. Returns a `stop` function to call from a `finally`.
   */
  protected startTypingIndicator(
    sendTyping: () => Promise<unknown>,
    refreshMs: number,
  ): () => void {
    void sendTyping().catch(() => {
      /* transient typing-indicator send failures are intentionally swallowed */
    });
    const interval = setInterval(() => {
      void sendTyping().catch(() => {
        /* transient typing-indicator send failures are intentionally swallowed */
      });
    }, refreshMs);
    return () => clearInterval(interval);
  }

  /** Reads one message's attachments into one outcome; see {@link resolveIncomingMedia}. */
  protected resolveIncomingMedia(
    items: IncomingAttachment[],
    userId: string,
    channelId?: string,
  ): Promise<MediaBatchOutcome> {
    return resolveIncomingMedia(
      {
        platform: this.platform,
        gaia: this.gaia,
        buildContext: (id, channel) => this.buildContext(id, channel),
        recordUpload: async (id, properties) =>
          this.analytics.capture(
            await this.resolveDistinctId(id),
            "bot:file_uploaded",
            properties,
          ),
      },
      items,
      userId,
      channelId,
    );
  }
}
