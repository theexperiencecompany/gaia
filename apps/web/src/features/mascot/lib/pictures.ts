import { decodeImage } from "@gaia/mascot-player";
import {
  type ComposedLook,
  PICTURE_PX,
  type PictureSlot,
  pictureKey,
} from "@shared/mascot/composeLook";
import type { BadgeText } from "@shared/mascot/nameBadge";
import type { MascotPicture } from "@shared/sign-in/mascot.types";
import { artUrl } from "@/features/mascot/config/art";

/** Enough to flick through the customiser without fetching a look twice. */
const KEPT = 80;

const decoded = new Map<string, Promise<MascotPicture>>();

async function loadImage(url: string): Promise<HTMLImageElement> {
  const image = new Image();
  image.src = url;
  await image.decode();
  return image;
}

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

/** Stack pictures into one, bottom first, with the name on top if there is one. */
async function flatten(
  urls: readonly string[],
  badge: BadgeText | null,
  px: number,
): Promise<Blob> {
  const images = await Promise.all(urls.map(loadImage));
  const canvas = document.createElement("canvas");
  canvas.width = px;
  canvas.height = px;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("No 2D canvas to draw GAIA's look on");
  for (const image of images) context.drawImage(image, 0, 0, px, px);
  if (badge) writeBadge(context, badge, px);
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (blob) resolve(blob);
      else reject(new Error("GAIA's look could not be drawn"));
    }, "image/png");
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
  const picture = flatten(paths.map(artUrl), badge, PICTURE_PX[slot])
    .then((blob) => blob.arrayBuffer())
    .then((bytes) => decodeImage(new Uint8Array(bytes)))
    .then(async (image) => {
      await image.decoded;
      return image;
    });
  decoded.set(key, picture);
  // A failed fetch must not be what the next try gets.
  picture.catch(() => decoded.delete(key));
  if (decoded.size > KEPT) {
    const [oldest] = decoded.keys();
    decoded.delete(oldest);
  }
  return picture;
}
