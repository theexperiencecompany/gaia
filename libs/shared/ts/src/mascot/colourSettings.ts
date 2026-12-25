import type { ComposedLook } from "./composeLook";

/** The glow is laid over the screen, so it is never solid. */
const GLOW_ALPHA = 140;

/** Every colour setting of the animated file and its colour as one number; 0 hides what it paints. */
export const colourSettings = ({
  colours,
}: Pick<ComposedLook, "colours">): [string, number][] =>
  Object.entries(colours).map(([name, hex]: [string, string | null]) => {
    if (hex === null) return [name, 0];
    const alpha = name === "eyeGlow" ? GLOW_ALPHA : 255;
    return [name, alpha * 0x1000000 + Number.parseInt(hex.slice(1), 16)];
  });
