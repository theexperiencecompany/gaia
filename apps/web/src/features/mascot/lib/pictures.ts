import {
  type ComposedLook,
  PICTURE_PX,
  type PictureSlot,
  pictureKey,
} from "@shared/mascot/composeLook";
import type { BadgeText } from "@shared/mascot/nameBadge";
import type { MascotPicture } from "@shared/sign-in/mascot.types";
import { oncePerFile } from "@shared/sign-in/oncePerFile";
import { artUrl } from "@/features/mascot/config/art";
import { drawPicture, playerPicture } from "./drawPicture";

/** Enough to flick through the customiser without fetching a look twice. */
const KEPT = 80;

const decoded = new Map<string, Promise<MascotPicture>>();

/** The player cannot write, so the name goes into the picture. */
function writeBadge(
  context: CanvasRenderingContext2D,
  { text, size, x, y, degrees, colour }: BadgeText,
  px: number,
) {
  context.translate(x * px, y * px);
  context.rotate((degrees * Math.PI) / 180);
  context.font = `800 ${size * px}px ui-rounded, system-ui, sans-serif`;
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.fillStyle = colour;
  context.fillText(text, 0, 0);
}

const artFiles = oncePerFile<Blob>();

/** A picture of the art folder, downloaded once: ahead of the pick that needs it, or by it. */
export function artFile(
  path: string,
  priority: RequestPriority = "auto",
): Promise<Blob> {
  return artFiles(artUrl(path), async (url) => {
    const file = await fetch(url, { priority });
    if (!file.ok)
      throw new Error(`GAIA's picture ${path} did not load: ${file.status}`);
    return file.blob();
  });
}

/** Pictures as one, bottom first, with the name on top if there is one. */
async function flatten(
  paths: readonly string[],
  badge: BadgeText | null,
  px: number,
): Promise<MascotPicture> {
  const files = await Promise.all(paths.map((path) => artFile(path)));
  // One by itself is already the size the animated file wants.
  if (files.length === 1 && !badge) return playerPicture(files[0]);
  const images = await Promise.all(
    files.map((file) => createImageBitmap(file)),
  );
  return drawPicture(px, px, (context) => {
    for (const image of images) {
      context.drawImage(image, 0, 0, px, px);
      image.close();
    }
    if (badge) writeBadge(context, badge, px);
  });
}

/** The one picture a setting takes for a look; null when nothing goes there. */
export async function pictureFor(
  look: ComposedLook,
  slot: PictureSlot,
): Promise<MascotPicture | null> {
  const paths = look.pictures[slot];
  if (paths.length === 0) return null;
  const key = pictureKey(look, slot);
  const known = decoded.get(key);
  if (known) return known;
  const badge = slot === "lookTop" ? look.badge : null;
  const picture = flatten(paths, badge, PICTURE_PX[slot]);
  decoded.set(key, picture);
  // A failed fetch must not be what the next try gets.
  picture.catch(() => decoded.delete(key));
  if (decoded.size > KEPT) {
    const [oldest] = decoded.keys();
    decoded.delete(oldest);
  }
  return picture;
}
