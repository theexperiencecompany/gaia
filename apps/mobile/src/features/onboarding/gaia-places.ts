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
}

const DRAWN: Record<
  "hello" | "top",
  { y: number; size: number; title: number }
> = {
  hello: { y: 281, size: 230, title: 437 },
  top: { y: 145, size: 138, title: 241 },
};

/** Where GAIA stands on a step: the same place throughout, but for hello. */
export function layoutOf(
  step: Step,
  screen: { width: number; height: number; insetTop: number },
): Layout {
  const { y, size, title } = step === "hello" ? DRAWN.hello : DRAWN.top;
  const scale = Math.min(1, screen.height / DRAWN_HEIGHT);
  return {
    gaia: {
      x: screen.width / 2,
      y: screen.insetTop + y * scale,
      size: size * scale,
    },
    titleTop: screen.insetTop + title * scale,
  };
}
