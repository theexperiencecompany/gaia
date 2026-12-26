import type { LivePhotoFrame, LivePhotos } from "@gaia/shared/bots";
import { edit, type Space } from "spectrum-ts";
import { customizedMiniApp } from "spectrum-ts/providers/imessage";

/**
 * Photon's own iMessage extension. Its shared lines refuse a card from any other
 * (PERMISSION_DENIED), so GAIA's name goes on one only from a dedicated line.
 */
const SPECTRUM_EXTENSION = {
  appName: "Spectrum",
  teamId: "P8XT6232SL",
  extensionBundleId: "codes.photon.Spectrum.MessagesExtension",
  appStoreId: 6777616651,
} as const;
/** Each line is read at a glance as it changes; past this it is a sentence, not a status. */
const CARD_LINE_MAX = 90;

const cut = (text: string) =>
  text.length > CARD_LINE_MAX
    ? `${text.slice(0, CARD_LINE_MAX - 1).trimEnd()}…`
    : text;

/** One frame as a card: the page, and what GAIA is doing on it. */
async function browserCard({ url, caption, page, download }: LivePhotoFrame) {
  const { data } = await download();
  return customizedMiniApp({
    ...SPECTRUM_EXTENSION,
    url,
    layout: {
      image: new Uint8Array(data),
      caption: cut(caption),
      ...(page && { subcaption: cut(page) }),
      // Read out, and shown in the chat list and on the lock screen, where the picture is not.
      summary: caption,
    },
  });
}

/**
 * A browser run's card in iMessage. A photo sent there can never change, but an app card can.
 * Messages moves an updated card to the bottom of the chat and notifies, so updates are paced
 * by the platform's editIntervalMs.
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
