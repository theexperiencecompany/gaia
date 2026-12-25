import path from "node:path";
import { contrastRatio } from "@gaia/shared/utils/contrast";
import sharp from "sharp";
import { expect, it } from "vitest";

const SKINS = path.resolve(
  __dirname,
  "../../../../libs/shared/assets/mascot/skin",
);
/** A skin's thumbnail: the ball in the middle, and a ring just inside its edge. */
const SIZE = 320;
const EDGE = 122;
/** Below this a colour is lost on a white page. */
const SEEN = 1.15;

const hex = (channels: Uint8Array) =>
  `#${[...channels].map((value) => value.toString(16).padStart(2, "0")).join("")}`;

/** Contrast with white along the lower edge, from the right side to the left. */
async function lowerEdge(skin: string): Promise<number[]> {
  const pixels = await sharp(path.join(SKINS, skin, "thumb.webp"))
    .flatten({ background: "#ffffff" })
    .raw()
    .toBuffer();
  return Array.from({ length: 76 }, (_, step) => {
    const angle = ((15 + step * 2) * Math.PI) / 180;
    const x = Math.round(SIZE / 2 + EDGE * Math.cos(angle));
    const y = Math.round(SIZE / 2 + EDGE * Math.sin(angle));
    const at = (y * SIZE + x) * 3;
    return contrastRatio(hex(pixels.subarray(at, at + 3)), "#ffffff");
  });
}

it.each(["pearl", "porcelain", "snow", "astronaut"])(
  "a %s GAIA is round on a white page",
  async (skin) => {
    const lost = (await lowerEdge(skin)).filter((ratio) => ratio < SEEN);
    expect(lost).toEqual([]);
  },
);
