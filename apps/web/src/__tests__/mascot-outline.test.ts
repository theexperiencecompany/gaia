import path from "node:path";
import { MASCOT_SKINS } from "@gaia/shared/mascot/skinCatalog";
import { contrastRatio } from "@gaia/shared/utils/contrast";
import sharp from "sharp";
import { expect, it } from "vitest";

const SKINS = path.resolve(
  __dirname,
  "../../../../libs/shared/assets/mascot/skin",
);
/** A thumbnail's width, and how far from its middle the ball's edge is looked for, in pixels. */
const SIZE = 320;
const EDGE = [120, 121, 122, 123, 124];
/** The lower edge, from the right side round to the left, in degrees. */
const FROM = 15;
const TO = 165;
const STEP = 2;
/** Below this contrast a colour is lost on a white page. */
const SEEN = 1.15;
/** A white petal or stripe on the edge is fine; a chin that is gone is longer than this. */
const LONGEST_GAP = 20;

/** A pale sliver at the very bottom, like Sunshine's was: the founder has not chosen yet. */
const UNDECIDED = new Set(["mint", "teal", "emerald"]);

const hex = (channels: Uint8Array) =>
  `#${[...channels].map((value) => value.toString(16).padStart(2, "0")).join("")}`;

/** The longest unbroken stretch of a skin's lower edge that is lost on white, in degrees. */
async function longestGap(
  skin: string,
  size: number,
  edge: readonly number[] = EDGE,
): Promise<number> {
  const pixels = await sharp(path.join(SKINS, skin, "thumb.webp"))
    .flatten({ background: "#ffffff" })
    .raw()
    .toBuffer();
  const isLost = (degrees: number) => {
    const angle = (degrees * Math.PI) / 180;
    return edge.every((radius) => {
      const x = Math.round(SIZE / 2 + radius * size * Math.cos(angle));
      const y = Math.round(SIZE / 2 + radius * size * Math.sin(angle));
      const at = (y * SIZE + x) * 3;
      return contrastRatio(hex(pixels.subarray(at, at + 3)), "#ffffff") < SEEN;
    });
  };
  let longest = 0;
  let gap = 0;
  for (let degrees = FROM; degrees <= TO; degrees += STEP) {
    gap = isLost(degrees) ? gap + STEP : 0;
    longest = Math.max(longest, gap);
  }
  return longest;
}

it.each(Object.entries(MASCOT_SKINS).filter(([skin]) => !UNDECIDED.has(skin)))(
  "%s is round on a white page",
  async (skin, { size }) => {
    expect(await longestGap(skin, size)).toBeLessThanOrEqual(LONGEST_GAP);
  },
);

// Their detail breaks the edge up, so a lost chin is many short gaps: at the edge itself there are none.
it.each(["pearl", "porcelain", "astronaut"] as const)(
  "%s keeps the shade along its chin",
  async (skin) => {
    expect(await longestGap(skin, MASCOT_SKINS[skin].size, [122])).toBe(0);
  },
);
