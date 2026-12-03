/**
 * Builds the {@link FollowSurface} an adapter hands to {@link ConversationFollowers}:
 * retries sends/cards, delivers files & notices to the channel or DM requester,
 * respects WhatsApp notification windows, and records reaction analytics.
 *
 * @module
 */
import type { GaiaClient } from "../api";
import type { OutboundAttachment } from "../consumer/envelope";
import type {
  ConversationSurface,
  FollowSurface,
} from "../conversation/follower.types";
import type { OutboundNotifications, PlatformName } from "../types";
import { retryTransientPlatformCall } from "../utils/delivery-errors";
import { urlFilename } from "../utils/media";
import { REACTION_OUTCOME } from "../utils/reaction-outcome";

export interface BuildFollowSurfaceParams {
  surface: ConversationSurface;
  platform: PlatformName;
  platformUserId: string;
  channelId: string | null;
  gaia: GaiaClient;
  outboundNotifications?: OutboundNotifications;
  deliverOutbound: (
    destinationId: string,
    text: string,
    isChannel: boolean,
  ) => Promise<void>;
  deliverOutboundFile: (
    destinationId: string,
    attachment: OutboundAttachment,
    isChannel: boolean,
    runUpload: (upload: () => Promise<void>) => Promise<void>,
  ) => Promise<void>;
  recordNativeReaction: (platformUserId: string) => Promise<void>;
}

/**
 * The adapter's surface as a follower renders to it: files and notices go to the
 * channel, or the user's DM when channelId is null, through the same platform
 * sends a backend message uses; a browser run's progress always goes to the DM.
 */
export function buildFollowSurface({
  surface,
  platform,
  platformUserId,
  channelId,
  gaia,
  outboundNotifications: notifications,
  deliverOutbound,
  deliverOutboundFile,
  recordNativeReaction,
}: BuildFollowSurfaceParams): FollowSurface {
  const destination = channelId ?? platformUserId;
  const isChannel = channelId !== null;
  const send: ConversationSurface["send"] = (text, replyTo) =>
    retryTransientPlatformCall(() => surface.send(text, replyTo));
  const surfaceSendCard = surface.sendCard;
  const sendCard: ConversationSurface["sendCard"] = surfaceSendCard
    ? (card) => retryTransientPlatformCall(() => surfaceSendCard(card))
    : undefined;
  const windowClosed = async (to: string, toChannel: boolean) =>
    notifications !== undefined &&
    (await notifications.windowClosed(to, toChannel));
  const noticeTo =
    (to: string, toChannel: boolean, post: (text: string) => Promise<void>) =>
    async (bubbles: string[]) => {
      if (notifications && (await notifications.windowClosed(to, toChannel))) {
        await notifications.deliver(to, bubbles.join("\n\n"));
        return;
      }
      // react-doctor-disable-next-line async-await-in-loop -- bubbles must land on the platform in order
      for (const bubble of bubbles) await post(bubble);
    };
  const sendNotice = noticeTo(destination, isChannel, async (bubble) => {
    await send(bubble, null);
  });
  const requester = {
    sendNotice: isChannel
      ? noticeTo(platformUserId, false, (bubble) =>
          retryTransientPlatformCall(() =>
            deliverOutbound(platformUserId, bubble, false),
          ),
        )
      : sendNotice,
    sendPhoto: (url: string, caption: string) =>
      deliverOutboundFile(
        platformUserId,
        {
          url,
          filename: urlFilename(url),
          content_type: null,
          caption,
        },
        false,
        retryTransientPlatformCall,
      ),
  };
  return {
    ...surface,
    send,
    ...(sendCard ? { sendCard } : {}),
    prepareCard: (entry, conversationId) =>
      gaia.prepareBotCard(platform, platformUserId, conversationId, entry),
    requester,
    // Read when a line needs one: most follows link to neither.
    links: {
      get pricing() {
        return gaia.getPricingUrl();
      },
    },
    windowClosed: () => windowClosed(destination, isChannel),
    sendFile: (fileConversationId, file) =>
      deliverOutboundFile(
        destination,
        {
          conversation_id: fileConversationId,
          path: file.path,
          filename: file.path.split("/").pop() ?? file.path,
          content_type: file.content_type,
          // The bot user never sees the web card, so the file carries its link.
          caption: file.short_url,
        },
        isChannel,
        retryTransientPlatformCall,
      ),
    sendNotice,
    sendPhoto: (url, caption) =>
      deliverOutboundFile(
        destination,
        {
          url,
          filename: urlFilename(url),
          content_type: null,
          caption,
        },
        isChannel,
        retryTransientPlatformCall,
      ),
    react: async (platformMessageId, emoji, replaces) => {
      const outcome = await surface.react(platformMessageId, emoji, replaces);
      if (outcome === REACTION_OUTCOME.ATTACHED) {
        await recordNativeReaction(platformUserId);
      }
      return outcome;
    },
  };
}
