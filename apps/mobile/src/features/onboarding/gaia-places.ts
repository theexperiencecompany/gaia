import type { Step } from "./steps";

/** Drawn for a phone this tall, under a notch; a shorter one keeps the proportions. */
const DRAWN_HEIGHT = 844;

export interface Place {
  /** The middle of the ball, in points from the top left of the screen. */
  x: number;
  y: number;
  /** The ball's width. */
  size: number;
}

export interface Layout {
  gaia: Place;
  /** Where the title starts, from the top of the screen. */
  titleTop: number;
  sheetTop: number;
  /** How much smaller than drawn everything is on a short phone. */
  scale: number;
}

/** Measured from under the notch. */
interface Drawn {
  y: number;
  size: number;
  title: number;
}

const TOP: Drawn = { y: 145, size: 138, title: 241 };
const DRAWN: Partial<Record<Scene, Drawn>> = {
  hello: { y: 281, size: 230, title: 437 },
  customise: { y: 279, size: 142, title: 507 },
  wardrobe: { y: 177, size: 186, title: 293 },
  paywall: { y: 131, size: 158, title: 231 },
};
/** Where the wardrobe's sheet starts, under its name and what is picked. */
const SHEET_TOP = 367;

/** A step, or what a step opened: the wardrobe, or the plans. */
export type Scene = Step | "wardrobe" | "paywall";

export interface Screen {
  width: number;
  height: number;
  insetTop: number;
}

const scaleOf = ({ height }: Screen) => Math.min(1, height / DRAWN_HEIGHT);

/** Where GAIA stands: the same place throughout, but for hello and its own two steps. */
export function layoutOf(scene: Scene, screen: Screen): Layout {
  const { y, size, title } = DRAWN[scene] ?? TOP;
  const scale = scaleOf(screen);
  return {
    gaia: {
      x: screen.width / 2,
      y: screen.insetTop + y * scale,
      size: size * scale,
    },
    titleTop: screen.insetTop + title * scale,
    sheetTop: screen.insetTop + SHEET_TOP * scale,
    scale,
  };
}
