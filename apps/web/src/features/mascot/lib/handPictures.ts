import type { MascotPicture } from "@shared/sign-in/mascot.types";
import { drawPicture, loadImage } from "./drawPicture";

const LOGO_PX = 340;
const SHADOW_PX = 16;
/** A paper is held big enough to read. */
const PAPER_PX = 1000;
const SAMPLE_PX = 24;

/** Whether a logo is all black, drawn for light pages: GAIA's screen is dark. */
function isBlack(logo: HTMLImageElement): boolean {
  const canvas = document.createElement("canvas");
  canvas.width = SAMPLE_PX;
  canvas.height = SAMPLE_PX;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) return false;
  context.drawImage(logo, 0, 0, SAMPLE_PX, SAMPLE_PX);
  const { data } = context.getImageData(0, 0, SAMPLE_PX, SAMPLE_PX);
  let shown = 0;
  let black = 0;
  for (let i = 0; i < data.length; i += 4) {
    if (data[i + 3] < 128) continue;
    shown += 1;
    if (Math.max(data[i], data[i + 1], data[i + 2]) < 60) black += 1;
  }
  return shown > 0 && black / shown > 0.9;
}

/** An app's logo by itself, with a soft shadow that lifts it off GAIA. */
export async function appLogo(src: string): Promise<MascotPicture> {
  const logo = await loadImage(src);
  return drawPicture(LOGO_PX, LOGO_PX, (context) => {
    const room = LOGO_PX - SHADOW_PX * 4;
    const scale = room / Math.max(logo.naturalWidth, logo.naturalHeight, 1);
    const width = logo.naturalWidth * scale;
    const height = logo.naturalHeight * scale;
    context.shadowColor = "rgba(3, 17, 40, 0.75)";
    context.shadowBlur = SHADOW_PX;
    context.shadowOffsetY = SHADOW_PX / 4;
    if (isBlack(logo)) context.filter = "invert(1)";
    context.drawImage(
      logo,
      (LOGO_PX - width) / 2,
      (LOGO_PX - height) / 2,
      width,
      height,
    );
  });
}

/** A paper as it is. */
export async function paperPicture(src: string): Promise<MascotPicture> {
  const image = await loadImage(src);
  const scale = PAPER_PX / Math.max(image.naturalWidth, image.naturalHeight, 1);
  const width = image.naturalWidth * scale;
  const height = image.naturalHeight * scale;
  return drawPicture(width, height, (context) =>
    context.drawImage(image, 0, 0, width, height),
  );
}
