import { contrastRatio } from "@gaia/shared/utils/contrast";
import { type Box, type Point, WORD_SIZE } from "./shapes";

/** Where everything of the opening goes on one screen, in points. */
export interface Layout {
  width: number;
  height: number;
  /** The window: as wide as the screen, and hanging below its foot. */
  box: Box;
  /** How wide what is in the window gets. */
  column: number;
  /** How wide GAIA is once it is grown. */
  ball: number;
  /** Where the middle of GAIA waits before it falls. */
  high: number;
  /** Where the spark comes from. */
  from: Point;
  word: { left: number; top: number; scale: number };
}

interface Screen {
  width: number;
  height: number;
  /** What the notch and the home bar take. */
  insets: { top: number; bottom: number };
  /** How tall what is in the window is, with its own room for the home bar. */
  content: number;
}

/** The room, before anything lights it. The native splash is this same colour. */
export const ROOM_COLOUR = "#091c30";
/** Whether something small on this colour is better dark than white. */
export const isPale = (colour: string): boolean =>
  contrastRatio(colour, ROOM_COLOUR) > contrastRatio(colour, "#ffffff");
export const EDGE_RADIUS = 34;
/** The window runs off the foot of the screen, so its line leaves there and only its top corners are seen. */
const HANGS_BELOW = 40;
/** What is in the window stays a column on a wide screen. */
const WIDEST = 420;
const HEAD_ROOM = 8;
/** GAIA always has at least this far to fall. */
const LEAST_FALL = 40;
const WORD_SHARE = 0.7;

export function layOut({ width, height, insets, content }: Screen): Layout {
  const ball = Math.min(150, Math.max(116, height * 0.165));
  const highest = insets.top + HEAD_ROOM + ball / 2;
  const y = Math.max(height - content, highest + ball / 2 + LEAST_FALL);
  const scale = (Math.min(width, WIDEST) * WORD_SHARE) / WORD_SIZE.width;
  return {
    width,
    height,
    box: { x: 0, y, w: width, h: height - y + HANGS_BELOW },
    column: Math.min(width, WIDEST),
    ball,
    high: Math.max(highest, y - ball * 1.35),
    from: { x: width / 2, y: height - 40 },
    word: {
      left: width / 2 - (WORD_SIZE.width * scale) / 2,
      top: height / 2 - WORD_SIZE.middle * scale,
      scale,
    },
  };
}
