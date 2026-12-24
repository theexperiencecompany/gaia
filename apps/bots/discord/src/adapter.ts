/**
 * Discord bot adapter for GAIA.
 *
 * Extends {@link BaseBotAdapter} to wire unified commands and events
 * to Discord.js APIs. Handles Discord-specific concerns:
 *
 * - **Slash commands** via `InteractionCreate` events
 * - **Rich embeds** via Discord's native `EmbedBuilder`
 * - **Ephemeral replies** via `MessageFlags.Ephemeral`
 * - **3-second interaction deadline** via auto-deferral
 * - **Typing indicators** via `sendTyping()` with 8s refresh
 * - **DM and @mention** handling via `MessageCreate` events
 * - **Rotating presence** cycling fun statuses every 3 minutes
 * - **DM welcome embed** sent to first-time DM users
 * - **Context menu commands** for Summarize and Add as Todo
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
  formatBotError,
  handleCardTap,
  hashLogIdentifier,
  type MediaBatchOutcome,
  neverReopened,
  type OutboundFile,
  type PlatformName,
  REACTION_OUTCOME,
  type ReactionOutcome,
  recordBotFailure,
  renderForPlatform,
  type SentMessage,
  sanitizeErrorForLog,
  setPlatformConnected,
  wideLog,
  withWideEvent,
} from "@gaia/shared/bots";
import {
  ActionRowBuilder,
  type BaseMessageOptions,
  ButtonBuilder,
  ButtonStyle,
  type ChatInputCommandInteraction,
  Client,
  EmbedBuilder,
  Events,
  GatewayIntentBits,
  type Message,
  type MessageContextMenuCommandInteraction,
  MessageFlags,
  Partials,
  type SendableChannels,
  type User,
} from "discord.js";
import { renderDiscordCard } from "./card";

/** Sends text or a rendered card to wherever this Discord turn replies. */
type DiscordSend = (payload: string | BaseMessageOptions) => Promise<Message>;

import { downloadDiscordAttachment, extractDiscordMedia } from "./media";
import { ROTATING_STATUSES, STATUS_ROTATION_INTERVAL_MS } from "./statuses";

/** Discord shows the typing indicator for ~10s; refresh just before it expires. */
const TYPING_REFRESH_INTERVAL_MS = 8000;

/**
 * Discord-specific implementation of the GAIA bot adapter.
 *
 * Manages the Discord.js `Client` lifecycle and translates between
 * Discord's interaction/message APIs and the unified command system.
 */
export class DiscordAdapter extends BaseBotAdapter {
  readonly platform: PlatformName = "discord";
  protected readonly defaultServerPort = 3200;
  private client!: Client;
  private token!: string;
  private statusRotationTimer: ReturnType<typeof setInterval> | null = null;
  private statusIndex = Math.floor(Math.random() * ROTATING_STATUSES.length); // NOSONAR typescript:S2245
  private readonly adapterLogger = createBotLogger("discord", "adapter");

  // ---------------------------------------------------------------------------
  // Lifecycle
  // ---------------------------------------------------------------------------

  /** Creates the Discord.js Client with the required intents and partials. */
  protected async initialize(): Promise<void> {
    const token = process.env.DISCORD_BOT_TOKEN;
    if (!token) {
      throw new Error("DISCORD_BOT_TOKEN is required");
    }
    this.token = token;

    this.client = new Client({
      intents: [
        GatewayIntentBits.Guilds,
        GatewayIntentBits.GuildMessages,
        GatewayIntentBits.MessageContent,
        GatewayIntentBits.DirectMessages,
      ],
      partials: [Partials.Channel, Partials.Message],
    });
  }

  /**
   * Registers unified commands as Discord slash command handlers.
   *
   * Each command is dispatched via the `InteractionCreate` event. The
   * `/gaia` command is special-cased to use the adapter's streaming
   * `handleGaiaInteraction` method instead of the unified execute function.
   */
  protected async registerCommands(_commands: BotCommand[]): Promise<void> {
    // Commands are dispatched in the InteractionCreate handler in registerEvents
  }

  /**
   * Registers Discord event listeners:
   * - `ClientReady` — sets rotating presence, logs the bot's tag
   * - `InteractionCreate` — dispatches slash and context menu commands, and card button taps
   * - `MessageCreate` — handles DMs and @mentions
   */
  protected async registerEvents(): Promise<void> {
    this.client.once(Events.ClientReady, (c) => {
      void withWideEvent(
        "client_ready",
        {
          platform: this.platform,
          component: "adapter",
          bot_tag: c.user.tag,
        },
        async () => {
          this.startStatusRotation(c.user);
          // discord.js can't reconstruct a DM channel from a cold MESSAGE_CREATE
          // (no type/recipients), so an uncached channel drops DMs after a
          // restart; pre-warm each linked user's DM to cache it.
          await this.prewarmDmChannels();
        },
      );
    });

    // discord.js emits gateway and websocket failures as 'error'; with no listener
    // the EventEmitter throws and takes the bot down. Recorded like Slack's app.error.
    this.client.on(Events.Error, (error) => {
      void withWideEvent(
        "bot_runtime_error",
        {
          platform: this.platform,
          component: "adapter",
          operation: "gateway_error",
        },
        async () => {
          recordBotFailure("discord_client_error", error);
        },
      );
    });

    this.client.on(Events.ClientReady, () =>
      this.recordGatewayConnection(true),
    );
    // A shard that re-identifies after a drop emits ShardReady, never ClientReady again.
    this.client.on(Events.ShardReady, () => this.recordGatewayConnection(true));
    this.client.on(Events.ShardResume, () =>
      this.recordGatewayConnection(true),
    );
    // ShardDisconnect fires only once a shard gives up, so a shard stuck retrying is caught here.
    this.client.on(Events.ShardReconnecting, () =>
      this.recordGatewayConnection(false),
    );
    this.client.on(Events.ShardDisconnect, () =>
      this.recordGatewayConnection(false),
    );

    this.client.on(Events.InteractionCreate, async (interaction) => {
      const receivedAt = Date.now();
      if (interaction.isChatInputCommand()) {
        await this.handleInteraction(interaction, receivedAt);
        return;
      }
      if (interaction.isMessageContextMenuCommand()) {
        await this.handleContextMenuInteraction(interaction, receivedAt);
        return;
      }
      if (interaction.isButton()) {
        // "Suggest changes": ask; the answer is an ordinary message in this chat.
        const prompt = decodeCardReplyData(interaction.customId);
        if (prompt) {
          await withWideEvent(
            "card_reply_prompt",
            {
              platform: this.platform,
              component: "adapter",
              user_hash: hashLogIdentifier(interaction.user.id),
              channel_hash: hashLogIdentifier(interaction.channelId),
            },
            async () => {
              try {
                await interaction.reply({
                  content: CARD_REPLY_PROMPTS[prompt],
                  flags: MessageFlags.Ephemeral,
                });
              } catch (error) {
                wideLog.error("card_reply_prompt_failed", undefined, error);
                wideLog.fail("card_reply_prompt_failed");
              }
            },
          );
          return;
        }
        const actionId = decodeCardActionData(interaction.customId);
        if (!actionId) return;
        // A card's invoke button: perform it, then re-render the card.
        await handleCardTap({
          gaia: this.gaia,
          user: {
            platform: this.platform,
            platformUserId: interaction.user.id,
          },
          actionId,
          acknowledge: async () => {
            await interaction.deferUpdate();
          },
          show: async (result) => {
            await interaction.followUp({
              content: result.message,
              flags: MessageFlags.Ephemeral,
            });
            if (result.card) {
              try {
                await interaction.editReply(renderDiscordCard(result.card));
              } catch (error) {
                wideLog.warning(
                  "card_redraw_failed",
                  sanitizeErrorForLog(error),
                );
              }
            }
          },
        });
      }
    });

    this.client.on(Events.MessageCreate, async (message) => {
      const receivedAt = Date.now();
      if (message.partial) {
        try {
          await message.fetch();
        } catch (error) {
          this.adapterLogger.error(
            "partial_message_fetch_failed",
            { message_id: message.id },
            error,
          );
          return;
        }
      }

      if (message.author.bot) return;
      if (!this.client.user) return;

      const isDM = !message.guild;
      if (!isDM && !message.mentions.has(this.client.user)) return;

      const botId = this.client.user.id;
      // discord.js runs handlers concurrently: a user's posts still go in arrival order.
      await this.arrivals.run(message.author.id, () =>
        isDM
          ? this.handleDMMessage(message, receivedAt)
          : this.handleMentionMessage(message, botId, receivedAt),
      );
    });
  }

  /** Moves the connection gauge and logs the gateway transition as its own event. */
  private recordGatewayConnection(connected: boolean): void {
    void withWideEvent(
      "gateway_connection",
      {
        platform: this.platform,
        component: "adapter",
        operation: connected ? "gateway_connected" : "gateway_disconnected",
      },
      async () => {
        setPlatformConnected(this.platform, connected);
      },
    );
  }

  /** Logs in to Discord. */
  protected async start(): Promise<void> {
    await this.client.login(this.token);
  }

  /** Destroys the Discord client connection and clears the status timer. */
  protected async stop(): Promise<void> {
    if (this.statusRotationTimer) {
      clearInterval(this.statusRotationTimer);
      this.statusRotationTimer = null;
    }
    this.client.destroy();
    setPlatformConnected(this.platform, false);
  }

  /**
   * Returns the underlying Discord.js Client.
   * Exposed for `deploy-commands.ts` and testing.
   */
  getClient(): Client {
    return this.client;
  }

  /**
   * Resolves where an outbound message is sent: the channel itself for a
   * group/channel conversation, else the user, whose `send` is their DM.
   */
  private async resolveOutboundTarget(
    destinationId: string,
    isChannel: boolean,
  ): Promise<SendableChannels | User> {
    if (!isChannel) return this.client.users.fetch(destinationId);
    const channel = await this.client.channels.fetch(destinationId);
    if (channel?.isTextBased() && "send" in channel) return channel;
    throw new Error(
      `Discord destination ${destinationId} is not a sendable text channel`,
    );
  }

  protected async deliverOutbound(
    destinationId: string,
    text: string,
    isChannel: boolean,
  ): Promise<void> {
    const target = await this.resolveOutboundTarget(destinationId, isChannel);
    await target.send(text);
  }

  protected override async deliverOutboundCard(
    destinationId: string,
    card: Card,
    isChannel: boolean,
  ): Promise<void> {
    const target = await this.resolveOutboundTarget(destinationId, isChannel);
    await target.send(renderDiscordCard(card));
  }

  /**
   * Uploads an agent-generated file artifact as a message attachment: into the
   * channel when `isChannel`, else a DM to the stored Discord user id.
   */
  protected override async sendOutboundFile(
    destinationId: string,
    { data, filename, caption }: OutboundFile,
    isChannel: boolean,
  ): Promise<void> {
    const target = await this.resolveOutboundTarget(destinationId, isChannel);
    await target.send({
      content: caption,
      files: [{ attachment: data, name: filename }],
    });
  }

  protected override async reactToMessage(
    destinationId: string,
    platformMessageId: string,
    emoji: string,
    isChannel: boolean,
    replaces: string | null,
  ): Promise<ReactionOutcome> {
    try {
      const channel = isChannel
        ? await this.client.channels.fetch(destinationId)
        : await (await this.client.users.fetch(destinationId)).createDM();
      if (!channel?.isTextBased() || !("messages" in channel)) {
        throw new Error(
          `Discord destination ${destinationId} has no fetchable messages`,
        );
      }
      const message = await channel.messages.fetch(platformMessageId);
      // Discord reactions add up, so GAIA's earlier one comes off before the new one goes on.
      if (replaces && replaces !== emoji) {
        await message.reactions.resolve(replaces)?.users.remove();
      }
      await message.react(emoji);
      return REACTION_OUTCOME.ATTACHED;
    } catch (err) {
      this.adapterLogger.warn("outbound_reaction_attach_failed", {
        ...(err instanceof Error
          ? { error_type: err.name, error: err.message }
          : { error: String(err) }),
      });
      return REACTION_OUTCOME.ATTACH_FAILED;
    }
  }

  /**
   * Opens (and thereby caches) the DM channel for every linked Discord user.
   *
   * Without this, discord.js drops inbound DMs whose channel isn't cached — it
   * can't rebuild a DM channel from a bare MESSAGE_CREATE (no type/recipients).
   * A long-running prod bot caches these naturally by DMing users; a freshly
   * restarted bot starts cold, so we warm them explicitly. Best-effort: failures
   * for individual users (left the server, etc.) are logged and skipped.
   */
  private async prewarmDmChannels(): Promise<void> {
    let linked: string[];
    try {
      linked = await this.gaia.listLinkedPlatformUserIds(this.platform);
    } catch (error) {
      wideLog.error("dm_prewarm_list_failed", undefined, error);
      return;
    }
    let cached = 0;
    for (const userId of linked) {
      try {
        const user = await this.client.users.fetch(userId);
        await user.createDM();
        cached++;
      } catch (error) {
        wideLog.warning("dm_prewarm_user_failed", {
          user_hash: hashLogIdentifier(userId),
          error_type: error instanceof Error ? error.name : "Unknown",
        });
      }
    }
    wideLog.set({ linked_count: linked.length, prewarmed_count: cached });
  }

  // ---------------------------------------------------------------------------
  // Presence rotation
  // ---------------------------------------------------------------------------

  /** Starts cycling through {@link ROTATING_STATUSES} every 3 minutes. */
  private startStatusRotation(user: NonNullable<Client["user"]>): void {
    const setStatus = () => {
      const status = ROTATING_STATUSES[this.statusIndex];
      user.setPresence({
        status: "online",
        activities: [{ name: status.name, type: status.type }],
      });
      this.statusIndex = (this.statusIndex + 1) % ROTATING_STATUSES.length;
    };

    setStatus();
    this.statusRotationTimer = setInterval(
      setStatus,
      STATUS_ROTATION_INTERVAL_MS,
    );
  }

  // ---------------------------------------------------------------------------
  // Interaction handling
  // ---------------------------------------------------------------------------

  /**
   * Routes a Discord slash command interaction to the appropriate handler.
   *
   * Special-cases the `/gaia` command to use streaming; all other commands
   * go through the unified `dispatchCommand` path.
   */
  private async handleInteraction(
    interaction: ChatInputCommandInteraction,
    receivedAt: number,
  ): Promise<void> {
    const name = interaction.commandName;
    if (name === "gaia") {
      await this.handleGaiaInteraction(interaction, receivedAt);
      return;
    }

    const target = this.createInteractionTarget(interaction);
    const args = this.extractInteractionArgs(interaction, name);

    await this.dispatchCommand(name, target, args);
  }

  /**
   * Handles the `/gaia` slash command with Discord-specific streaming.
   *
   * Uses a public deferred reply + `editReply` / `followUp` to stream
   * the response while respecting Discord's interaction model.
   */
  private async handleGaiaInteraction(
    interaction: ChatInputCommandInteraction,
    receivedAt: number,
  ): Promise<void> {
    const message = interaction.options.getString("message", true);
    const userId = interaction.user.id;
    const channelId = interaction.channelId;
    const isDm = !interaction.guild;

    await interaction.deferReply();

    await this.postAndFollow(
      {
        message,
        platform: "discord",
        platformUserId: userId,
        channelId,
        isDm,
        receivedAt,
      },
      this.interactionSurface(interaction),
      async (authUrl: string) => {
        const publicContent =
          "To use GAIA, please authenticate first. Check your DMs for the link.";
        const publicContentFallback =
          "To use GAIA, please authenticate first. An ephemeral link has been sent above.";
        try {
          await interaction.user.send(
            renderForPlatform(buildAuthLinkMessage(authUrl), "discord"),
          );
          await interaction.editReply({ content: publicContent });
        } catch (dmError) {
          wideLog.warning("auth_dm_failed", sanitizeErrorForLog(dmError));
          await interaction.followUp({
            content: renderForPlatform(
              buildAuthLinkMessage(authUrl),
              "discord",
            ),
            ephemeral: true,
          });
          await interaction.editReply({ content: publicContentFallback });
        }
      },
    );
  }

  /**
   * Handles right-click context menu commands on messages.
   * Supports "Summarize with GAIA" and "Add as Todo".
   */
  private async handleContextMenuInteraction(
    interaction: MessageContextMenuCommandInteraction,
    receivedAt: number,
  ): Promise<void> {
    const name = interaction.commandName;
    // Which context-menu action ran is the one thing the downstream `chat`
    // boundary cannot record (it has no command field), so this line stays.
    this.adapterLogger.info("context_menu_received", {
      command: name,
      user_hash: hashLogIdentifier(interaction.user.id),
      channel_hash: hashLogIdentifier(interaction.channelId),
    });
    const content = interaction.targetMessage.content;
    const userId = interaction.user.id;
    const channelId = interaction.channelId;

    await interaction.deferReply({ flags: MessageFlags.Ephemeral });

    if (!content.trim()) {
      await interaction.editReply({
        content: "That message has no text content to work with.",
      });
      return;
    }

    if (name === "Summarize with GAIA") {
      await this.streamContextMenuReply(
        interaction,
        userId,
        channelId,
        `Summarize the following message in 2-3 concise sentences:\n\n"${content.slice(0, 1000)}"`,
        "Summary",
        receivedAt,
      );
      return;
    }

    if (name === "Add as Todo") {
      const title = content.slice(0, 200).replaceAll(/\n/g, " ").trim();
      await this.streamContextMenuReply(
        interaction,
        userId,
        channelId,
        `Add this as a todo item: "${title}"`,
        "Todo Added",
        receivedAt,
      );
    }
  }

  /**
   * Posts a context-menu action (Summarize, Add as Todo) and follows its reply.
   * Both share the wiring; only the prompt and the bold header differ. The header
   * owns the deferred reply and each bubble is a follow-up of its own, keeping
   * bubbles under Discord's 2000-character limit.
   */
  private async streamContextMenuReply(
    interaction: MessageContextMenuCommandInteraction,
    userId: string,
    channelId: string,
    message: string,
    header: string,
    receivedAt: number,
  ): Promise<void> {
    await interaction.editReply({ content: `**${header}**` });
    await this.postAndFollow(
      {
        message,
        platform: "discord",
        platformUserId: userId,
        channelId,
        isDm: !interaction.guild,
        receivedAt,
      },
      this.interactionSurface(interaction, { headerOwnsReply: true }),
      async (authUrl: string) => {
        const link = renderForPlatform(
          buildAuthLinkMessage(authUrl),
          "discord",
        );
        try {
          await interaction.editReply({ content: link });
        } catch (replyError) {
          wideLog.warning("auth_reply_failed", sanitizeErrorForLog(replyError));
          await interaction.user.send(link);
        }
      },
    );
  }

  /**
   * The interaction a slash command or context-menu action follows into: the
   * first message fills the deferred reply (unless a header owns it), the rest
   * are follow-ups. Interactions have no typing indicator and no reply target.
   */
  private interactionSurface(
    interaction:
      | ChatInputCommandInteraction
      | MessageContextMenuCommandInteraction,
    { headerOwnsReply = false }: { headerOwnsReply?: boolean } = {},
  ): ConversationSurface {
    let replyFilled = headerOwnsReply;
    return {
      send: async (content) => {
        if (!replyFilled) {
          replyFilled = true;
          const reply = await interaction.editReply({ content });
          return {
            id: reply.id,
            edit: async (updated: string) => {
              await interaction.editReply({ content: updated });
            },
          };
        }
        const followUp = await interaction.followUp({ content });
        return {
          id: followUp.id,
          edit: async (updated: string) => {
            await followUp.edit({ content: updated });
          },
        };
      },
      sendCard: async (card: Card) => {
        if (!replyFilled) {
          replyFilled = true;
          await interaction.editReply(renderDiscordCard(card));
          return;
        }
        await interaction.followUp(renderDiscordCard(card));
      },
      reopen: neverReopened("discord"),
      react: (platformMessageId, emoji, replaces) =>
        this.reactToMessage(
          interaction.channelId,
          platformMessageId,
          emoji,
          true,
          replaces,
        ),
      startTyping: () => () => undefined,
    };
  }

  /** The channel a DM or mention follows into. */
  private messageSurface(message: Message): ConversationSurface {
    const channel = message.channel as SendableChannels;
    return message.guild
      ? this.channelSurface(channel, message.channelId, true)
      : this.channelSurface(channel, message.author.id, false);
  }

  protected async resumeSurface({
    platform_user_id: userId,
    channel_id: channelId,
    is_dm: isDm,
  }: ActiveBotConversation): Promise<ConversationSurface> {
    if (isDm || !channelId) {
      const dm = await (await this.client.users.fetch(userId)).createDM();
      return this.channelSurface(dm, userId, false);
    }
    const channel = await this.client.channels.fetch(channelId);
    if (!channel?.isTextBased() || !("send" in channel)) {
      throw new Error(
        `Discord destination ${channelId} is not a sendable text channel`,
      );
    }
    return this.channelSurface(channel, channelId, true);
  }

  /**
   * A channel a conversation follows into: native replies, reactions on the
   * user's messages (addressed as reactToMessage addresses them), and typing.
   */
  private channelSurface(
    channel: SendableChannels,
    reactDestination: string,
    isChannel: boolean,
  ): ConversationSurface {
    return {
      send: async (content, replyTo) => {
        const sent = await channel.send({
          content,
          ...(replyTo
            ? { reply: { messageReference: replyTo, failIfNotExists: false } }
            : {}),
        });
        return {
          id: sent.id,
          edit: async (updated: string) => {
            await sent.edit(updated);
          },
        };
      },
      sendCard: async (card: Card) => {
        await channel.send(renderDiscordCard(card));
      },
      reopen: neverReopened("discord"),
      react: (platformMessageId, emoji, replaces) =>
        this.reactToMessage(
          reactDestination,
          platformMessageId,
          emoji,
          isChannel,
          replaces,
        ),
      startTyping: () => this.startMentionTyping(channel),
    };
  }

  // ---------------------------------------------------------------------------
  // Mention / DM handling
  // ---------------------------------------------------------------------------

  /**
   * Reads every attachment on a Discord message through the shared pipeline
   * and sends its notice (rejections, skipped files); null when the message
   * carries no media.
   */
  private async resolveDiscordMedia(
    message: Message,
    caption: string,
    userId: string,
    send: (text: string) => Promise<unknown>,
  ): Promise<MediaBatchOutcome | null> {
    const extracted = extractDiscordMedia(message);
    if (extracted.length === 0) return null;

    const outcome = await this.resolveIncomingMedia(
      extracted.map(({ url, media }) => ({
        media: { ...media, caption: caption || undefined },
        download: (maxBytes: number) =>
          downloadDiscordAttachment(url, maxBytes),
      })),
      userId,
      message.channelId,
    );
    if (outcome.notice) await send(outcome.notice);
    return outcome;
  }

  /**
   * Handles DM messages with authenticated streaming.
   *
   * Sends a welcome embed to first-time users before processing their message.
   */
  private async handleDMMessage(
    message: Message,
    receivedAt: number,
  ): Promise<void> {
    const userId = message.author.id;

    if (await this.shouldSendWelcome(userId)) {
      await this.sendDMWelcome(message);
    }

    const send: DiscordSend = (payload) =>
      (message.channel as { send: DiscordSend }).send(payload);

    const caption = message.content.trim();
    const media = await this.resolveDiscordMedia(
      message,
      caption,
      userId,
      send,
    );
    const content = media ? media.text : caption;
    const attachments = media?.attachments ?? [];

    if (!content && attachments.length === 0) {
      // Every attachment was rejected and its notice already sent.
      if (media) return;
      await send("How can I help you?");
      return;
    }

    try {
      await this.postAndFollow(
        {
          message: content,
          platform: "discord",
          platformUserId: userId,
          channelId: message.channelId,
          isDm: true,
          platformMessageId: message.id,
          receivedAt,
          ...(attachments.length > 0
            ? {
                fileIds: attachments.map((a) => a.fileId),
                fileData: attachments,
              }
            : {}),
        },
        this.messageSurface(message),
        async (authUrl: string) => {
          await send(
            renderForPlatform(buildAuthLinkMessage(authUrl), "discord"),
          );
        },
      );
    } catch (error) {
      this.adapterLogger.error(
        "dm_message_processing_failed",
        {
          user_hash: hashLogIdentifier(userId),
          channel_hash: hashLogIdentifier(message.channelId),
        },
        error,
      );
      await send(formatBotError(error));
    }
  }

  /**
   * Sends a rich welcome embed to a first-time DM user.
   *
   * Includes a direct link to the GAIA instance this bot serves.
   */
  private async sendDMWelcome(message: Message): Promise<void> {
    const embed = new EmbedBuilder()
      .setColor(0x6366f1)
      .setTitle("Hey, I'm GAIA 👋")
      .setDescription(
        "Your personal AI, built to think ahead, remember everything, and get things done with you.\n\nHere's what I can do right in Discord:",
      )
      .addFields(
        {
          name: "Chat",
          value:
            "Just type anything: ask questions, brainstorm, think out loud.",
          inline: false,
        },
        {
          name: "Todos",
          value:
            "Capture tasks with `/todo add`, or right-click any message → **Add as Todo**.",
          inline: false,
        },
        {
          name: "Workflows",
          value:
            "Run automations with `/workflow` and delegate whole projects.",
          inline: false,
        },
        {
          name: "Link your account",
          value:
            "Run `/auth` to connect GAIA so I remember you and your context.",
          inline: false,
        },
      )
      .setFooter({
        text: "Tip: right-click any message to summarize it or save it as a todo.",
      })
      .setTimestamp();

    const row = new ActionRowBuilder<ButtonBuilder>().addComponents(
      new ButtonBuilder()
        .setLabel("Open GAIA")
        .setURL(this.config.gaiaFrontendUrl)
        .setStyle(ButtonStyle.Link),
      new ButtonBuilder()
        .setLabel("Read the Docs")
        .setURL("https://docs.heygaia.io")
        .setStyle(ButtonStyle.Link),
    );

    try {
      await (
        message.channel as {
          send: (opts: {
            embeds: EmbedBuilder[];
            components: ActionRowBuilder<ButtonBuilder>[];
          }) => Promise<Message>;
        }
      ).send({ embeds: [embed], components: [row] });
    } catch (error) {
      this.adapterLogger.error(
        "welcome_send_failed",
        { user_hash: hashLogIdentifier(message.author.id) },
        error,
      );
    }
  }

  /**
   * Handles @mention messages in guild channels.
   *
   * Strips the bot's own mention tag and posts the rest, following the
   * conversation in the channel.
   */
  private async handleMentionMessage(
    message: Message,
    botId: string,
    receivedAt: number,
  ): Promise<void> {
    const caption = message.content
      .replace(new RegExp(`<@!?${botId}>`, "g"), "")
      .trim();

    const send = this.createMentionSender(message);

    const media = await this.resolveDiscordMedia(
      message,
      caption,
      message.author.id,
      send,
    );
    const content = media ? media.text : caption;
    const attachments = media?.attachments ?? [];

    if (!content && attachments.length === 0) {
      // Every attachment was rejected and its notice already sent.
      if (media) return;
      await message.reply("How can I help you?");
      return;
    }

    await this.streamMentionReply(
      message,
      send,
      content,
      attachments,
      receivedAt,
    );
  }

  /**
   * Builds the reply sender for a mention: DMs send to the channel directly,
   * guild channels reply to the triggering message.
   */
  private createMentionSender(message: Message): DiscordSend {
    const isDM = !message.guild;
    return isDM
      ? (payload) => (message.channel as { send: DiscordSend }).send(payload)
      : (payload) => message.reply(payload);
  }

  /**
   * Starts the typing indicator when the channel supports it, returning a
   * stop function (a no-op when typing is unavailable).
   */
  private startMentionTyping(channel: SendableChannels): () => void {
    if (!("sendTyping" in channel))
      return () => {
        /* channel has no typing indicator */
      };
    return this.startTypingIndicator(
      () => (channel as { sendTyping: () => Promise<void> }).sendTyping(),
      TYPING_REFRESH_INTERVAL_MS,
    );
  }

  /**
   * Sends the "link your account" prompt for a mention: DM-first, with a
   * public fallback when the user's DMs are closed.
   */
  private async sendMentionAuthPrompt(
    message: Message,
    send: DiscordSend,
    authUrl: string,
  ): Promise<void> {
    let dmSent = false;
    try {
      await message.author.send(
        renderForPlatform(buildAuthLinkMessage(authUrl), "discord"),
      );
      dmSent = true;
    } catch (dmError) {
      // The public message below tells the user to open their DMs.
      wideLog.warning("auth_dm_failed", sanitizeErrorForLog(dmError));
    }
    await send(
      dmSent
        ? "To use GAIA here, please link your account. Check your DMs for the link."
        : "To use GAIA here, please link your account. Enable DMs from server members and try again, or use /auth in a private message.",
    );
  }

  /** Posts a mention's message and follows its conversation in the channel. */
  private async streamMentionReply(
    message: Message,
    send: DiscordSend,
    content: string,
    attachments: BotFileData[],
    receivedAt: number,
  ): Promise<void> {
    try {
      await this.postAndFollow(
        {
          message: content,
          platform: "discord",
          platformUserId: message.author.id,
          channelId: message.channelId,
          isDm: !message.guild,
          platformMessageId: message.id,
          receivedAt,
          ...(attachments.length > 0
            ? {
                fileIds: attachments.map((a) => a.fileId),
                fileData: attachments,
              }
            : {}),
        },
        this.messageSurface(message),
        (authUrl: string) => this.sendMentionAuthPrompt(message, send, authUrl),
      );
    } catch (error) {
      this.adapterLogger.error(
        "mention_message_processing_failed",
        {
          user_hash: hashLogIdentifier(message.author.id),
          channel_hash: hashLogIdentifier(message.channelId),
        },
        error,
      );
      await send(formatBotError(error));
    }
  }

  // ---------------------------------------------------------------------------
  // Message target factories
  // ---------------------------------------------------------------------------

  /**
   * Creates a {@link CardTarget} from a Discord slash command interaction.
   *
   * Auto-defers the interaction on the first send to avoid the 3-second deadline.
   * Supports ephemeral replies and cards as Discord-native embeds via `sendCard`.
   */
  private createInteractionTarget(
    interaction: ChatInputCommandInteraction,
  ): CardTarget {
    let deferred = false;

    // Defer with the correct visibility on the first send/sendEphemeral/sendCard call.
    // send()/sendCard() → public reply; sendEphemeral() → ephemeral reply.
    const deferIfNeeded = async (ephemeral: boolean) => {
      if (!deferred && !interaction.replied && !interaction.deferred) {
        await interaction.deferReply({
          flags: ephemeral ? MessageFlags.Ephemeral : undefined,
        });
        deferred = true;
      }
    };

    return {
      platform: "discord",
      userId: interaction.user.id,
      channelId: interaction.channelId,
      isDm: !interaction.guild,
      profile: {
        username: interaction.user.username,
        displayName: interaction.user.globalName ?? interaction.user.username,
      },

      send: async (text: string): Promise<SentMessage> => {
        await deferIfNeeded(false);
        await interaction.editReply({
          content: renderForPlatform(text, "discord"),
        });
        return {
          id: interaction.id,
          edit: async (t: string) => {
            await interaction.editReply({
              content: renderForPlatform(t, "discord"),
            });
          },
        };
      },

      sendEphemeral: async (text: string): Promise<SentMessage> => {
        await deferIfNeeded(true);
        await interaction.editReply({
          content: renderForPlatform(text, "discord"),
        });
        return {
          id: interaction.id,
          edit: async (t: string) => {
            await interaction.editReply({
              content: renderForPlatform(t, "discord"),
            });
          },
        };
      },

      sendCard: async (card: Card): Promise<SentMessage> => {
        await deferIfNeeded(false);
        await interaction.editReply(renderDiscordCard(card));
        return {
          id: interaction.id,
          edit: async (t: string) => {
            await interaction.editReply({
              content: renderForPlatform(t, "discord"),
              embeds: [],
              components: [],
            });
          },
        };
      },

      startTyping: async () => {
        return () => {
          /* slash-command replies need no typing indicator */
        };
      },
    };
  }

  /**
   * Extracts slash command arguments from a Discord interaction.
   *
   * Handles both top-level options and subcommand-specific options,
   * mapping them to a flat `Record<string, ...>` for the unified command system.
   */
  private extractInteractionArgs(
    interaction: ChatInputCommandInteraction,
    commandName: string,
  ): Record<string, string | number | boolean | undefined> {
    const args: Record<string, string | number | boolean | undefined> = {};

    // Check for subcommand first
    try {
      const sub = interaction.options.getSubcommand(false);
      if (sub) {
        args.subcommand = sub;
      }
    } catch {
      // No subcommand — fine
    }

    // Extract known option names based on the command definition
    const command = this.commands.get(commandName);
    if (!command) return args;

    const optionSources = command.subcommands
      ? command.subcommands.flatMap((s) => s.options || [])
      : command.options || [];

    for (const opt of optionSources) {
      try {
        if (opt.type === "integer") {
          const val = interaction.options.getInteger(opt.name);
          if (val !== null) args[opt.name] = val;
        } else if (opt.type === "boolean") {
          const val = interaction.options.getBoolean(opt.name);
          if (val !== null) args[opt.name] = val;
        } else {
          const val = interaction.options.getString(opt.name);
          if (val !== null) args[opt.name] = val;
        }
      } catch {
        // Option not present for this subcommand — fine
      }
    }

    return args;
  }
}
