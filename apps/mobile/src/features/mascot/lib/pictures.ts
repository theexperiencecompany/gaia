import type {
  ComposedLook,
  PictureSlot,
} from "@gaia/shared/mascot/composeLook";
import { heldLogoPath } from "@gaia/shared/mascot/heldLogos";
import { type RiveImage, RiveImages } from "@rive-app/react-native";
import { mascotNative } from "../../../../modules/mascot";
import { artFile } from "./art";

/** The pixels the animated file lays its pictures out for: the shell covers the ball, the rest the whole figure. */
const PICTURE_PX: Record<PictureSlot, number> = {
  skin: 880,
  lookBack: 1000,
  lookBody: 1000,
  lookFace: 1000,
  lookTop: 1000,
};
/** Enough to flick through the wardrobe without reading a look twice. */
const KEPT = 40;

const loaded = new Map<string, Promise<RiveImage>>();

/** Load each address once, and forget one that failed so the next try starts over. */
function once(key: string, load: () => Promise<RiveImage>): Promise<RiveImage> {
  const known = loaded.get(key);
  if (known) return known;
  const picture = load();
  loaded.set(key, picture);
  picture.catch(() => loaded.delete(key));
  if (loaded.size > KEPT) {
    const [oldest] = loaded.keys();
    if (oldest !== undefined) loaded.delete(oldest);
  }
  return picture;
}

/** What a picture setting shows for a look, by name: the same name is the same picture. */
export function pictureKey(look: ComposedLook, slot: PictureSlot): string {
  const badge = slot === "lookTop" && look.badge ? look.badge.text : "";
  return [slot, ...look.pictures[slot], badge].filter(Boolean).join(" ");
}

/** The one picture a setting takes for a look; undefined when nothing goes there. */
export async function pictureFor(
  look: ComposedLook,
  slot: PictureSlot,
): Promise<RiveImage | undefined> {
  const paths = look.pictures[slot];
  if (paths.length === 0) return undefined;
  const badge = slot === "lookTop" ? look.badge : null;
  return once(pictureKey(look, slot), async () => {
    const files = await Promise.all(paths.map(artFile));
    const [only] = files;
    // A picture by itself is already the size the file wants.
    const uri =
      files.length === 1 && only && !badge
        ? only.uri
        : await mascotNative.flatten(
            [...files.map(({ hash }) => hash), badge?.text ?? ""].join(" "),
            files.map(({ uri: address }) => address),
            PICTURE_PX[slot],
            badge,
          );
    return RiveImages.loadFromURLAsync(uri);
  });
}

/** A picture for GAIA's hands: one of our app logos, or anything else the phone can read. */
export const heldPicture = (src: string): Promise<RiveImage> =>
  once(`held ${src}`, async () => {
    const logo = heldLogoPath(src);
    return RiveImages.loadFromURLAsync(logo ? (await artFile(logo)).uri : src);
  });
