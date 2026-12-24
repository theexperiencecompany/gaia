const FAVICON_SAMPLE_PX = 10;
/** A tile brings its own background, so only a mark on transparency can vanish. */
const TILE_COVERAGE = 0.85;
const DARK_INK = 60;
const WHITE_INK = 200;

/**
 * The favicon scaled down to 10x10, so the browser does the averaging. Only readable because
 * next/image serves it from this origin: the favicon service sends no CORS header.
 */
function readPixels(image: HTMLImageElement): Uint8ClampedArray | null {
  const canvas = document.createElement("canvas");
  canvas.width = FAVICON_SAMPLE_PX;
  canvas.height = FAVICON_SAMPLE_PX;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.drawImage(image, 0, 0, FAVICON_SAMPLE_PX, FAVICON_SAMPLE_PX);
  return ctx.getImageData(0, 0, FAVICON_SAMPLE_PX, FAVICON_SAMPLE_PX).data;
}

/** The class that inverts a one-tone mark in the theme it would vanish in; empty when it shows in both. */
export function flipFor(data: Uint8ClampedArray | null): string {
  if (!data) return "";
  const sum = [0, 0, 0];
  let ink = 0;
  for (let i = 0; i < data.length; i += 4) {
    const alpha = data[i + 3] / 255;
    ink += alpha;
    for (let channel = 0; channel < 3; channel += 1) {
      sum[channel] += data[i + channel] * alpha;
    }
  }
  const isTile = ink / (data.length / 4) > TILE_COVERAGE;
  if (ink === 0 || isTile) return "";
  const average = sum.map((total) => total / ink);
  if (Math.max(...average) < DARK_INK) return "flip-on-dark";
  if (Math.min(...average) > WHITE_INK) return "flip-on-light";
  return "";
}

/** The class a loaded favicon needs, read from its own pixels. */
export function faviconFlip(image: HTMLImageElement): string {
  return flipFor(readPixels(image));
}
