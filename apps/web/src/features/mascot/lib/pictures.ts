import { decodeImage } from "@rive-app/webgl2";
import type { PictureSlot } from "@shared/mascot/composeLook";

/** A picture as the animated file takes it; the player does not export the type. */
type ImageWrapper = Awaited<ReturnType<typeof decodeImage>>;

/** The pixels the animated file lays its pictures out for: the shell covers the ball, the rest the whole figure. */
const PICTURE_PX: Record<PictureSlot, number> = {
  skin: 880,
  lookBack: 1000,
  lookBody: 1000,
  lookFace: 1000,
  lookTop: 1000,
};
/** Enough to flick through the customiser without fetching a look twice. */
const KEPT = 80;

const decoded = new Map<string, Promise<ImageWrapper>>();

/** Only the shells the website shows are here; the whole set is in libs/shared/assets/mascot. */
const PICTURES = "/images/mascot";

async function loadBitmap(path: string): Promise<HTMLImageElement> {
  const image = new Image();
  image.src = `${PICTURES}/${path}`;
  await image.decode();
  return image;
}

/** Stack pictures into one, bottom first. */
async function flatten(urls: readonly string[], px: number): Promise<Blob> {
  const bitmaps = await Promise.all(urls.map(loadBitmap));
  const canvas = document.createElement("canvas");
  canvas.width = px;
  canvas.height = px;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("No 2D canvas to draw GAIA's look on");
  for (const bitmap of bitmaps) context.drawImage(bitmap, 0, 0, px, px);
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (blob) resolve(blob);
      else reject(new Error("GAIA's look could not be drawn"));
    }, "image/png");
  });
}

async function decode(
  slot: PictureSlot,
  urls: readonly string[],
): Promise<ImageWrapper> {
  const blob = await flatten(urls, PICTURE_PX[slot]);
  return decodeImage(new Uint8Array(await blob.arrayBuffer()));
}

/** The one picture a setting takes for a stack of them; null when nothing goes there. */
export async function pictureFor(
  slot: PictureSlot,
  urls: readonly string[],
): Promise<ImageWrapper | null> {
  if (urls.length === 0) return null;
  const key = `${slot} ${urls.join(" ")}`;
  const known = decoded.get(key);
  if (known) return known;
  const picture = decode(slot, urls);
  decoded.set(key, picture);
  // A failed fetch must not be what the next try gets.
  picture.catch(() => decoded.delete(key));
  if (decoded.size > KEPT) {
    const [oldest] = decoded.keys();
    decoded.delete(oldest);
  }
  return picture;
}
