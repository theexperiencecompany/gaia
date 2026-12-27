import { decodeImage } from "@gaia/mascot-player";
import type { MascotPicture } from "@shared/sign-in/mascot.types";

export async function loadImage(url: string): Promise<HTMLImageElement> {
  const image = new Image();
  image.src = url;
  await image.decode();
  return image;
}

/** A picture file as the animated file takes it. */
export async function playerPicture(file: Blob): Promise<MascotPicture> {
  const picture = await decodeImage(new Uint8Array(await file.arrayBuffer()));
  await picture.decoded;
  return picture;
}

/** A picture drawn here, as the animated file takes it. */
export async function drawPicture(
  width: number,
  height: number,
  draw: (context: CanvasRenderingContext2D) => void,
): Promise<MascotPicture> {
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width));
  canvas.height = Math.max(1, Math.round(height));
  const context = canvas.getContext("2d");
  if (!context) throw new Error("No 2D canvas to draw GAIA's picture on");
  draw(context);
  const blob = await new Promise<Blob>((resolve, reject) => {
    canvas.toBlob((drawn) => {
      if (drawn) resolve(drawn);
      else reject(new Error("GAIA's picture could not be drawn"));
    }, "image/png");
  });
  return playerPicture(blob);
}
