/** The accessory that has GAIA's name written on it. */
export const NAME_BADGE = "name-badge";

/** The white strip the name goes on, in the units every picture but the shell is drawn in: 800 across. */
const STRIP_WIDTH = 126;
const TALLEST = 36;

/** A name to write over a picture; lengths are shares of the picture's width. */
export interface BadgeText {
  text: string;
  size: number;
  /** The middle of the text. */
  x: number;
  y: number;
  degrees: number;
  colour: string;
}

const PICTURE = { left: -400, top: -440, width: 800 };
const STRIP = { x: -72, y: 178, degrees: -9 };

/** About how wide a character is for its size: Latin letters are narrow, most other scripts and emoji square. */
const widthOf = (character: string) =>
  (character.codePointAt(0) ?? 0) < 0x2000 ? 0.66 : 1.05;

/** GAIA's name as large as fits its badge. */
export function badgeText(name: string): BadgeText {
  const width = Array.from(name).reduce((sum, c) => sum + widthOf(c), 0);
  return {
    text: name,
    size: Math.min(TALLEST, STRIP_WIDTH / width) / PICTURE.width,
    x: (STRIP.x - PICTURE.left) / PICTURE.width,
    y: (STRIP.y - PICTURE.top) / PICTURE.width,
    degrees: STRIP.degrees,
    colour: "#1c3fae",
  };
}
