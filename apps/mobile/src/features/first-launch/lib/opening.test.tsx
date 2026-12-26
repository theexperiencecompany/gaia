import { describe, expect, it } from "vitest";
import { EDGE_RADIUS, layOut } from "./layout";
import {
  advance,
  BEATS,
  type Cue,
  createWorld,
  finish,
  hop,
  isCalm,
  skip,
  tip,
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

    it("fills the screen from side to side and to its foot, with a proper fall above", () => {
      const { screen } = SCREENS[name];
      const { box, ball, high } = openOn(name).layout;
      expect([box.x, box.w]).toEqual([0, screen.width]);
      // Its lower corners are round too, and must be out of sight.
      expect(box.y + box.h).toBeGreaterThanOrEqual(screen.height + EDGE_RADIUS);
      expect(screen.height - box.y).toBeGreaterThan(200);
      expect(box.y - ball / 2 - high).toBeGreaterThanOrEqual(40);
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

it("runs the line off the foot of the screen on both sides, and hands it to the glass", () => {
  const world = openOn("iPhone 17 Pro");
  const { width, height } = world.layout;
  play(world, BEATS.closed - 0.02);
  const { points } = world.line;
  const ends = [points[0], points[points.length - 1]];
  expect(ends.map(({ x }) => Math.round(x))).toEqual([0, width]);
  for (const { y } of ends) expect(y).toBeGreaterThan(height);
  expect(world.rim).toBe(0);

  play(world, BEATS.closed + 0.02);
  // From here on it costs no stroke.
  expect(world.line.points).toEqual([]);
  expect(world.rim).toBe(1);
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

it("answers a flurry of touches with one more hop at most, not one for each", () => {
  const world = openOn("iPhone 17 Pro");
  finish(world);
  const seat = world.gaia.y.now;
  let highest = seat;
  for (let i = 0; i < 12; i++) {
    hop(world);
    highest = Math.min(highest, play(world, world.t + 0.05).highest);
  }
  // They never add up: it goes as high as for one touch.
  expect(seat - world.layout.ball / 2 - highest).toBeLessThan(40);
  const { heard } = play(world, world.t + 3);
  const [lastLanding] = [heard.get("hop") ?? 0];
  expect(world.t - lastLanding).toBeGreaterThan(2.4);
  expect(world.phase).toBe("sit");
});

it("goes again for a touch in the air as soon as it is down, and then rests", () => {
  const world = openOn("iPhone 17 Pro");
  finish(world);
  hop(world);
  play(world, world.t + 0.1);
  hop(world);
  let landings = 0;
  for (const until = world.t + 2; world.t < until; ) {
    advance(world, FRAME_S);
    landings += world.cues.splice(0).filter((cue) => cue === "hop").length;
  }
  expect(landings).toBe(2);
});

it("moves only the light with the phone, softly, and rests again when the phone does", () => {
  const world = openOn("iPhone 17 Pro");
  finish(world);
  play(world, 13);
  const { x, y } = world.gaia;
  const before = [x.now, y.now, world.boxY.now];
  tip(world, { x: 1, y: -1 });
  advance(world, FRAME_S);
  expect(world.tilt.x.now).toBeLessThan(0.05);
  expect(isCalm(world)).toBe(false);
  play(world, 15);
  expect(world.tilt.x.now).toBeCloseTo(1, 1);
  expect(world.tilt.y.now).toBeCloseTo(-1, 1);
  expect([x.now, y.now, world.boxY.now]).toEqual(before);
  // A hand's tremble does not keep it awake.
  tip(world, { x: 0.99, y: -0.99 });
  advance(world, FRAME_S);
  expect(isCalm(world)).toBe(true);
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
