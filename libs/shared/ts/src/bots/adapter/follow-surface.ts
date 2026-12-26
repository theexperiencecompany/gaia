import type { AnalyticsContext } from "../../analytics";
import type {
  ConversationSurface,
  FollowSurface,
} from "../conversation/follower.types";
import type { OutboundNotifications } from "../types";
import { retryTransientPlatformCall } from "../utils/delivery-errors";
import { REACTION_OUTCOME } from "../utils/reaction-outcome";
import { type LivePhotos, postLivePhoto } from "./live-photo";
import {
  deliverOutboundFile,
  deliverPhoto,
  type OutboundDeliveryDeps,
} from "./outbound-delivery";

/** What a follower's surface needs from the adapter beyond its platform surface. */
export interface FollowSurfaceDeps {
  delivery: OutboundDeliveryDeps;
  outboundNotifications: OutboundNotifications | undefined;
  livePhotos: LivePhotos | undefined;
  analyticsFor: (platformUserId: string) => Promise<AnalyticsContext>;
}

/**
 * The adapter's surface as a follower renders to it: files and notices go to the
 * channel, or the user's DM when channelId is null, through the same platform
 * sends a backend message uses; a browser run's progress always goes to the DM.
 * Sends and cards are retried on transient platform errors. A reaction the platform accepted is captured as bot:reaction_delivered.
 */
export function buildFollowSurface(
  deps: FollowSurfaceDeps,
  surface: ConversationSurface,
  platformUserId: string,
  channelId: string | null,
): FollowSurface {
  const { delivery, livePhotos, outboundNotifications: notifications } = deps;
  const destination = channelId ?? platformUserId;
  const isChannel = channelId !== null;
  const { gaia, platform } = delivery;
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
            delivery.deliverOutbound(platformUserId, bubble, false),
          ),
        )
      : sendNotice,
    ...(livePhotos && {
      postLivePhoto: (url: string, caption: string, page: string | undefined) =>
        postLivePhoto(delivery, livePhotos, platformUserId, url, caption, page),
    }),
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
        delivery,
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
      deliverPhoto(delivery, destination, url, caption, isChannel),
    react: async (platformMessageId, emoji, replaces) => {
      const outcome = await surface.react(platformMessageId, emoji, replaces);
      if (outcome === REACTION_OUTCOME.ATTACHED) {
        const analytics = await deps.analyticsFor(platformUserId);
        analytics.client.capture(
          analytics.distinctId,
          "bot:reaction_delivered",
          { success: true, surface: "live", delivery: "native" },
        );
      }
      return outcome;
    },
  };
}
