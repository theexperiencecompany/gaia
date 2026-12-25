import { decodeImage } from "@gaia/mascot-player";
import type { MascotActivity } from "@shared/mascot/activity";
import {
  type ComposedLook,
  PICTURE_PX,
  type PictureSlot,
  pictureKey,
} from "@shared/mascot/composeLook";
import { heldLogoPath } from "@shared/mascot/heldLogos";
import type { BadgeText } from "@shared/mascot/nameBadge";
import type { MascotPicture } from "@shared/sign-in/mascot.types";
import { artUrl } from "@/features/mascot/config/art";
import { CALENDAR_PAGE } from "@/features/mascot/config/drawing";

/** What GAIA holds is drawn this large. */
const HELD_PX = 340;

export type CalendarDay = NonNullable<MascotActivity["date"]>;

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

/** A square picture drawn here, as the animated file takes it. */
async function drawPicture(
  px: number,
  draw: (context: CanvasRenderingContext2D) => void,
): Promise<MascotPicture> {
  const canvas = document.createElement("canvas");
  canvas.width = px;
  canvas.height = px;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("No 2D canvas to draw GAIA's look on");
  draw(context);
  const blob = await new Promise<Blob>((resolve, reject) => {
    canvas.toBlob((drawn) => {
      if (drawn) resolve(drawn);
      else reject(new Error("GAIA's look could not be drawn"));
    }, "image/png");
  });
  const picture = await decodeImage(new Uint8Array(await blob.arrayBuffer()));
  await picture.decoded;
  return picture;
}

/** Stack pictures into one, bottom first, with the name on top if there is one. */
async function flatten(
  urls: readonly string[],
  badge: BadgeText | null,
  px: number,
): Promise<MascotPicture> {
  const images = await Promise.all(urls.map(loadImage));
  return drawPicture(px, (context) => {
    for (const image of images) context.drawImage(image, 0, 0, px, px);
    if (badge) writeBadge(context, badge, px);
  });
}

/** A page of a calendar; the player cannot write, so the date is in the picture. */
export const calendarPicture = ({ day, month }: CalendarDay) =>
  once(`calendar ${day} ${month}`, () =>
    drawPicture(HELD_PX, (context) => {
      const px = HELD_PX;
      context.beginPath();
      context.roundRect(px * 0.08, px * 0.08, px * 0.84, px * 0.84, px * 0.12);
      context.clip();
      context.fillStyle = CALENDAR_PAGE.paper;
      context.fillRect(0, 0, px, px);
      context.fillStyle = CALENDAR_PAGE.band;
      context.fillRect(0, 0, px, px * 0.36);
      context.textAlign = "center";
      context.textBaseline = "middle";
      context.fillStyle = CALENDAR_PAGE.month;
      context.font = `800 ${px * 0.2}px ui-rounded, system-ui, sans-serif`;
      context.fillText(month, px / 2, px * 0.235);
      context.fillStyle = CALENDAR_PAGE.day;
      context.font = `800 ${px * 0.44}px ui-rounded, system-ui, sans-serif`;
      context.fillText(String(day), px / 2, px * 0.66);
    }),
  );

/** Draw each picture once, and forget one that failed so the next try starts over. */
function once(
  key: string,
  draw: () => Promise<MascotPicture>,
): Promise<MascotPicture> {
  const known = decoded.get(key);
  if (known) return known;
  const picture = draw();
  decoded.set(key, picture);
  picture.catch(() => decoded.delete(key));
  if (decoded.size > KEPT) {
    const [oldest] = decoded.keys();
    decoded.delete(oldest);
  }
  return picture;
}

/** A picture for GAIA's hands: one of our app logos, or anything else the page can load. */
export const heldPicture = (src: string): Promise<MascotPicture> =>
  once(`held ${src}`, () => {
    const logo = heldLogoPath(src);
    return flatten([logo ? artUrl(logo) : src], null, HELD_PX);
  });

/** The one picture a setting takes for a look; null when nothing goes there. */
export async function pictureFor(
  look: ComposedLook,
  slot: PictureSlot,
): Promise<MascotPicture | null> {
  const paths = look.pictures[slot];
  if (paths.length === 0) return null;
  const badge = slot === "lookTop" ? look.badge : null;
  return once(pictureKey(look, slot), () =>
    flatten(paths.map(artUrl), badge, PICTURE_PX[slot]),
  );
}
