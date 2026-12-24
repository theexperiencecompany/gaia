import { describe, expect, it } from "vitest";
import { layOut } from "./layout";
import {
  advance,
  BEATS,
  type Cue,
  createWorld,
  finish,
  hop,
  skip,
  type World,
} from "./opening";
import { wordPoints } from "./shapes";

const SCREENS = {
  "iPhone SE": {
    screen: { width: 375, height: 667, insets: { top: 20, bottom: 0 } },
    content: 431,
  },
  "iPhone 17 Pro": {
    screen: { width: 402, height: 874, insets: { top: 62, bottom: 34 } },
    content: 459,
  },
  "iPhone 17 Pro Max": {
    screen: { width: 440, height: 956, insets: { top: 62, bottom: 34 } },
    content: 459,
  },
  "largest text": {
    screen: { width: 402, height: 874, insets: { top: 62, bottom: 34 } },
    content: 1400,
  },
  iPad: {
    screen: { width: 820, height: 1180, insets: { top: 24, bottom: 20 } },
    content: 459,
  },
};
const FRAME_S = 1 / 60;

function openOn(name: keyof typeof SCREENS): World {
  const { screen, content } = SCREENS[name];
  return createWorld(layOut({ ...screen, content }), wordPoints());
}

/** Play on, frame by frame, and hear when each thing happened. */
function play(world: World, until: number, frame = FRAME_S) {
  const heard = new Map<Cue, number>();
  let highest = Number.POSITIVE_INFINITY;
  while (world.t < until) {
    advance(world, frame);
    for (const cue of world.cues.splice(0)) heard.set(cue, world.t);
    const { y, d } = world.gaia;
    if (world.t > BEATS.leave) highest = Math.min(highest, y.now - d.now / 2);
  }
  return { heard, highest };
}

describe.each(Object.keys(SCREENS) as (keyof typeof SCREENS)[])(
  "on %s",
  (name) => {
    it("lands GAIA on the music's beat, and never cuts it off at the notch", () => {
      const world = openOn(name);
      const { heard, highest } = play(world, 9);
      expect(heard.get("land")).toBeCloseTo(BEATS.land, 1);
      expect(
        Math.abs((heard.get("land") ?? 0) - BEATS.land),
      ).toBeLessThanOrEqual(1.5 * FRAME_S);
      expect(highest).toBeGreaterThan(SCREENS[name].screen.insets.top);
    });

    it("keeps the whole window on the screen", () => {
      const { screen } = SCREENS[name];
      const { box } = openOn(name).layout;
      expect(box.x).toBeGreaterThan(0);
      expect(box.h).toBeGreaterThan(200);
      expect(box.y + box.h).toBeLessThan(screen.height - screen.insets.bottom);
    });

    it("ends the same whether it was played or not", () => {
      const played = openOn(name);
      play(played, 14);
      const finished = openOn(name);
      finish(finished);
      for (const part of ["x", "y", "d", "show"] as const)
        expect(finished.gaia[part].now).toBeCloseTo(played.gaia[part].now, 0);
      expect(finished.sag.now).toBeCloseTo(played.sag.now, 0);
      expect(finished.look.fill.now).toBeCloseTo(played.look.fill.now, 1);
      expect(finished.line.points).toHaveLength(played.line.points.length);
    });
  },
);

it("stays on the beat on a phone that drops frames", () => {
  const { heard } = play(openOn("iPhone 17 Pro"), 9, 0.1);
  expect(heard.get("land")).toBeCloseTo(BEATS.land, 0);
});

it("closes the line into the window with no gap", () => {
  const world = openOn("iPhone 17 Pro");
  play(world, BEATS.closed + 0.05);
  const { points } = world.line;
  const [first, last] = [points[0], points[points.length - 1]];
  expect(Math.hypot(first.x - last.x, first.y - last.y)).toBeLessThan(2);
});

it("skips to just before the landing, once, and never past it", () => {
  const world = openOn("iPhone 17 Pro");
  play(world, 1);
  expect(skip(world)).toBe(true);
  expect(world.t).toBeCloseTo(5.78, 2);
  expect(world.cues).toEqual([]);
  expect(play(world, 8).heard.has("land")).toBe(true);
  expect(skip(world)).toBe(false);
});

it("hops when it is touched, and comes down where it was", () => {
  const world = openOn("iPhone 17 Pro");
  finish(world);
  const seat = world.gaia.y.now;
  hop(world);
  advance(world, 0.08);
  expect(world.gaia.y.now).toBeLessThan(seat - 10);
  expect(play(world, world.t + 3).heard.has("hop")).toBe(true);
  expect(world.gaia.y.now).toBeCloseTo(seat, 0);
});
