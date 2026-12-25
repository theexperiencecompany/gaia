import { decodeImage } from "@rive-app/webgl2";

/** A picture as the animated file takes it; the player does not export the type. */
type ImageWrapper = Awaited<ReturnType<typeof decodeImage>>;

const LOGO_PX = 340;
const SHADOW_PX = 16;
const PICTURE_PX = 420;
const SAMPLE_PX = 24;

async function load(src: string): Promise<HTMLImageElement> {
  const image = new Image();
  image.src = src;
  await image.decode();
  return image;
}

async function toPicture(
  width: number,
  height: number,
  draw: (context: CanvasRenderingContext2D) => void,
): Promise<ImageWrapper> {
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width));
  canvas.height = Math.max(1, Math.round(height));
  const context = canvas.getContext("2d");
  if (!context) throw new Error("No 2D canvas to draw what GAIA holds");
  draw(context);
  const blob = await new Promise<Blob | null>((resolve) =>
    canvas.toBlob(resolve, "image/png"),
  );
  if (!blob) throw new Error("What GAIA holds could not be drawn");
  return decodeImage(new Uint8Array(await blob.arrayBuffer()));
}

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
export async function appLogo(src: string): Promise<ImageWrapper> {
  const logo = await load(src);
  return toPicture(LOGO_PX, LOGO_PX, (context) => {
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

/** A picture as it is, no bigger than `longest`. */
export async function wholePicture(
  src: string,
  longest = PICTURE_PX,
): Promise<ImageWrapper> {
  const image = await load(src);
  const scale = longest / Math.max(image.naturalWidth, image.naturalHeight, 1);
  const width = image.naturalWidth * scale;
  const height = image.naturalHeight * scale;
  return toPicture(width, height, (context) =>
    context.drawImage(image, 0, 0, width, height),
  );
}
