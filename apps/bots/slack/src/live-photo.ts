import type { LivePhotoFrame, LivePhotos } from "@gaia/shared/bots";
import type { App } from "@slack/bolt";
import type { SlackCard } from "./card";

/** Block Kit limits (https://api.slack.com/reference/block-kit). */
const SECTION_TEXT_MAX = 3000;
const IMAGE_ALT_MAX = 2000;
/** An image block must name its image; a photo with no caption still needs a name. */
const PHOTO_ALT_FALLBACK = "Browser screenshot";

/** A live photo's frame: its image above its caption, already rendered as mrkdwn. */
function slackPhotoMessage({ url, caption }: LivePhotoFrame): SlackCard {
  const text = caption.slice(0, SECTION_TEXT_MAX);
  return {
    text: text || PHOTO_ALT_FALLBACK,
    blocks: [
      {
        type: "image",
        image_url: url,
        alt_text: text.slice(0, IMAGE_ALT_MAX) || PHOTO_ALT_FALLBACK,
      },
      ...(text
        ? [
            {
              type: "section" as const,
              text: { type: "mrkdwn" as const, text },
            },
          ]
        : []),
    ],
  };
}

/**
 * A photo message whose image is replaced by chat.update. Slack swaps an uploaded
 * file for no other, so the image is a block Slack loads by its URL.
 */
export function slackLivePhotos(
  chat: () => App["client"]["chat"],
  inDm: <Sent>(
    platformUserId: string,
    send: (channel: string) => Promise<Sent>,
  ) => Promise<Sent>,
): LivePhotos {
  return {
    post: (platformUserId, first) =>
      inDm(platformUserId, async (channel) => {
        const { ts } = await chat().postMessage({
          channel,
          ...slackPhotoMessage(first),
        });
        if (!ts) throw new Error("Slack chat.postMessage returned no ts");
        return {
          replace: async (next) => {
            await chat().update({ channel, ts, ...slackPhotoMessage(next) });
          },
        };
      }),
  };
}
