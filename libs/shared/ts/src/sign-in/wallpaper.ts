/** The desktop's own picture, clear and out of focus. */
export interface Wallpaper {
  sharp: HTMLImageElement;
  soft: HTMLCanvasElement;
  /** False when macOS would not say which picture it is, and this is a stand-in. */
  isReal: boolean;
}

const STAND_IN = { width: 1200, height: 780 };
const SOFT_WIDTH = 480;

function context(canvas: HTMLCanvasElement): CanvasRenderingContext2D {
  const pen = canvas.getContext("2d");
  if (!pen) throw new Error("No 2D canvas");
  return pen;
}

/** A calm blue picture of our own. */
function standIn(): string {
  const canvas = document.createElement("canvas");
  Object.assign(canvas, STAND_IN);
  const pen = context(canvas);
  pen.fillStyle = "#0a1c3c";
  pen.fillRect(0, 0, STAND_IN.width, STAND_IN.height);
  const lights = [
    [250, 180, 520, "#2f6fd0"],
    [980, 120, 420, "#5fb4ff"],
    [760, 640, 560, "#123f96"],
  ] as const;
  for (const [x, y, radius, colour] of lights) {
    const glow = pen.createRadialGradient(x, y, 0, x, y, radius);
    glow.addColorStop(0, colour);
    glow.addColorStop(1, `${colour}00`);
    pen.fillStyle = glow;
    pen.fillRect(0, 0, STAND_IN.width, STAND_IN.height);
  }
  return canvas.toDataURL("image/png");
}

export async function hangWallpaper(url: string | null): Promise<Wallpaper> {
  const sharp = new Image();
  sharp.src = url ?? standIn();
  await sharp.decode();
  const soft = document.createElement("canvas");
  soft.width = SOFT_WIDTH;
  soft.height = Math.round(
    (SOFT_WIDTH * sharp.naturalHeight) / sharp.naturalWidth,
  );
  const pen = context(soft);
  pen.filter = "blur(11px) saturate(1.25)";
  // Drawn past its edges, so the blur does not darken them.
  pen.drawImage(sharp, -24, -24, soft.width + 48, soft.height + 48);
  return { sharp, soft, isReal: url !== null };
}
