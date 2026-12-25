import { figureBox } from "@/features/mascot/config/figure";
import type { MascotLook } from "@/features/mascot/config/mascot";
import { createMascotPlayer } from "./player";

/** The ball's width in a still, in real pixels: sharp wherever the app shows one, on a dense screen. */
const BALL_PX = 400;
/** The new look eases in, and is settled by now. */
const SETTLED_MS = 700;

/** A canvas on the page but out of sight: the player animates nothing that has no size there. */
function hiddenCanvas(): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  const { width, height } = figureBox(BALL_PX / (window.devicePixelRatio || 1));
  canvas.setAttribute("aria-hidden", "true");
  Object.assign(canvas.style, {
    position: "fixed",
    top: "0",
    left: "-9999px",
    width: `${width}px`,
    height: `${height}px`,
  });
  document.body.append(canvas);
  return canvas;
}

/** Draw a look once, as a data URL. */
export async function drawStill(look: MascotLook): Promise<string> {
  const canvas = hiddenCanvas();
  try {
    const player = await createMascotPlayer(canvas);
    try {
      player.holdStill();
      await player.setLook(look);
      await new Promise((resolve) => setTimeout(resolve, SETTLED_MS));
      return canvas.toDataURL("image/webp", 0.9);
    } finally {
      player.destroy();
    }
  } finally {
    canvas.remove();
  }
}
