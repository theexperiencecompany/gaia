import type { LivePhotoFrame, LivePhotos } from "@gaia/shared/bots";
import { edit, type Space } from "spectrum-ts";
import { customizedMiniApp } from "spectrum-ts/providers/imessage";

/**
 * Whose card it is. Messages draws it for everyone; the extension these name, when it is on
 * their phone, is what a tap opens. An App Store id joins them once GAIA is published there.
 */
const GAIA_CARD = {
  appName: "GAIA",
  teamId: "7N4H4A28DG",
  extensionBundleId: "io.heygaia.gaiamobile.messages",
} as const;
/** Read at a glance as it changes; past this it is a sentence, not a status. */
const CARD_CAPTION_MAX = 90;
/** Laid over the picture, which Messages takes only with a title. */
const CARD_IMAGE_TITLE = "GAIA is on the web";

const cut = (text: string) =>
  text.length > CARD_CAPTION_MAX
    ? `${text.slice(0, CARD_CAPTION_MAX - 1).trimEnd()}…`
    : text;

/** One frame as a card: the page, and what GAIA is doing on it. */
async function browserCard({ url, caption, download }: LivePhotoFrame) {
  const { data } = await download();
  return customizedMiniApp({
    ...GAIA_CARD,
    url,
    layout: {
      image: new Uint8Array(data),
      imageTitle: CARD_IMAGE_TITLE,
      caption: cut(caption),
      // Read out, and shown in the chat list and on the lock screen, where the picture is not.
      summary: caption,
    },
  });
}

/**
 * A browser run's card in iMessage. A photo sent there can never change, but an app card can:
 * each frame is swapped into the same bubble, which sends no notification.
 */
export function imessageLivePhotos(
  openDm: (handle: string) => Promise<Space>,
): LivePhotos {
  return {
    post: async (handle, first) => {
      const space = await openDm(handle);
      const card = await space.send(await browserCard(first));
      if (!card) throw new Error("iMessage returned no app card to update");
      return {
        replace: async (next) => {
          await space.send(edit(await browserCard(next), card));
        },
      };
    },
  };
}
