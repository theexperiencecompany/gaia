import { EDGE_RADIUS, type Layout } from "./layout";
import {
  type Box,
  DOT,
  edgePoints,
  POINTS,
  type Point,
  relax,
  WORD_SIZE,
} from "./shapes";
import { aim, FEEL, put, type Spring, spring, step } from "./spring";
import type { Tilt } from "./tilt";

/** The beats, in seconds; the music is written to them. */
export const BEATS = {
  lift: 0.2,
  write: 0.8,
  written: 2.85,
  dot: 3.2,
  eyes: 4,
  smile: 4.33,
  leave: 4.8,
  closed: 5.95,
  land: 6.4,
} as const;
/** A touch goes to just before the landing: that part is worth seeing, and it is the quickest way to the window. */
const SKIPS_TO = BEATS.land - 0.62;
/** Long after the opening, when everything of it has come to rest. */
export const SETTLED = 12;
/** The words come this long after the landing. */
const WORDS_AFTER = 0.13;
/** And after this long the glass is full of light, and nothing of the landing is left. */
export const SETTLES_AFTER = 1.6;

const GRAVITY = 3900;
/** How far down the edge gives under GAIA, and how much of the fall goes into it. */
const REST = 7;
const GIVE = 0.42;
const HOP_SPEED = 430;
/** How wide the line is once it is the edge of a window. */
export const EDGE_WIDTH = 2.2;
const STRING = { k: 330, c: 9.5 };
/** The desktop's GAIA, whose dip and sight are drawn for a ball this wide. */
const DESKTOP_BALL = 172;
const FINEST_FRAME_S = 1 / 60;
const EYES_DOWN_S = 0.56;
const TOUCH_GLANCE_S = 1.2;

/** What GAIA's face, the words and the phone's knock answer to. */
export type Cue =
  | "eyes"
  | "smile"
  | "fall"
  | "land"
  | "hop"
  | "words"
  | "settled";

/** Everything that moves, as it is now. It lives on the UI thread. */
export interface World {
  layout: Layout;
  word: readonly Point[];
  t: number;
  /** How many of the beats have been. */
  beat: number;
  cues: Cue[];
  phase: "free" | "fall" | "sit";
  fallSpeed: number;
  landedAt: number;
  look: Record<"night" | "fill" | "glow" | "lamp" | "glint", Spring>;
  sag: Spring;
  boxY: Spring;
  boxH: Spring;
  gaia: Record<"x" | "y" | "d" | "show", Spring>;
  squash: number;
  eyes: { x: Spring; y: Spring };
  /** How the phone is tipped, which the light follows. */
  tilt: { x: Spring; y: Spring };
  glance: (Point & { until: number }) | null;
  lamp: Point;
  spark: Point & { alpha: number };
  /** The line while it is the pen's. */
  line: { points: Point[]; width: number; alpha: number };
  /** How strong the line is once it is the window's edge, which the glass draws itself. */
  rim: number;
  /** They touched GAIA in the air: it goes again as it comes down, once, however often they did. */
  hopsAgain: boolean;
}

const clamp = (v: number) => {
  "worklet";
  return Math.min(1, Math.max(0, v));
};
const smooth = (v: number) => {
  "worklet";
  const t = clamp(v);
  return t * t * (3 - 2 * t);
};
const eased = (v: number) => {
  "worklet";
  const t = clamp(v);
  return t < 0.5 ? 8 * t ** 4 : 1 - (-2 * t + 2) ** 4 / 2;
};

export function createWorld(
  layout: Layout,
  wordShape: readonly Point[],
): World {
  const { left, top, scale } = layout.word;
  return {
    layout,
    word: wordShape.map((p) => ({
      x: left + p.x * scale,
      y: top + p.y * scale,
    })),
    t: 0,
    beat: 0,
    cues: [],
    phase: "free",
    fallSpeed: 0,
    landedAt: Number.POSITIVE_INFINITY,
    look: {
      night: { ...spring(0, { k: 15, c: 7.7 }), goal: 1 },
      fill: spring(0, { k: 20, c: 8.9 }),
      glow: spring(0, { k: 20, c: 8.9 }),
      lamp: { ...spring(0, FEEL.travel), goal: 1 },
      glint: spring(0, FEEL.soft),
    },
    sag: spring(0, STRING),
    boxY: spring(layout.box.y, FEEL.soft),
    boxH: spring(layout.box.h, FEEL.soft),
    gaia: {
      x: spring(left + DOT.x * scale),
      y: spring(top + (DOT.y - 120) * scale),
      d: spring(DOT.across * scale * 0.6),
      show: spring(0),
    },
    squash: 0,
    eyes: { x: spring(0), y: spring(0) },
    tilt: { x: spring(0, FEEL.soft), y: spring(0, FEEL.soft) },
    glance: null,
    lamp: layout.from,
    spark: { ...layout.from, alpha: 0 },
    line: { points: [], width: 0, alpha: 0 },
    rim: 0,
    hopsAgain: false,
  };
}

export function boxOf(world: World): Box {
  "worklet";
  const { x, w } = world.layout.box;
  return { x, y: world.boxY.now, w, h: world.boxH.now };
}

/** Where the middle of GAIA is when it sits on the edge. */
function seatOf({ boxY, sag, gaia }: World): number {
  "worklet";
  return boxY.now + sag.now - gaia.d.now / 2 + 3;
}

/** Look at a point of the screen for a while. */
export function glanceAt(world: World, at: Point, seconds: number): void {
  "worklet";
  world.glance = { ...at, until: world.t + seconds };
}

/** What happens at each moment of the opening, in order. */
function playBeat(world: World, beat: number): void {
  "worklet";
  const { layout, gaia, cues } = world;
  const { box, ball, high, word } = layout;
  const small = DOT.across * word.scale;
  switch (beat) {
    case 0:
      aim(gaia.show, 1, FEEL.snap);
      aim(gaia.y, word.top + DOT.y * word.scale, { k: 260, c: 18 });
      aim(gaia.d, small, { k: 260, c: 18 });
      return;
    case 1:
      gaia.d.speed += 180 * word.scale;
      cues.push("eyes");
      return;
    case 2:
      cues.push("smile");
      return;
    case 3: {
      // Up out of the way as the line leaves from under it, watching it go round.
      const rise = { k: 44, c: 12.2 };
      aim(gaia.y, high, rise);
      aim(gaia.x, layout.width / 2, rise);
      aim(gaia.d, ball, rise);
      glanceAt(world, { x: box.x, y: box.y + box.h }, 0.5);
      return;
    }
    case 4:
      glanceAt(world, { x: box.x + box.w, y: box.y + 40 }, 0.6);
      return;
    case 5:
      put(gaia.x, layout.width / 2);
      put(gaia.y, high);
      put(gaia.d, ball);
      world.fallSpeed = 0;
      world.phase = "fall";
      cues.push("fall");
      return;
    default:
      return;
  }
}

/** When each beat of `playBeat` is. GAIA lets go at the one moment that has it land on the music's. */
function beatTimes({ box, ball, high }: Layout): number[] {
  "worklet";
  const drop = box.y + 3 - ball / 2 - high;
  return [
    BEATS.dot - 0.17,
    BEATS.eyes,
    BEATS.smile,
    BEATS.leave + 0.06,
    BEATS.leave + 0.54,
    BEATS.land - Math.sqrt((2 * drop) / GRAVITY),
  ];
}

/** Somebody touched it. */
export function hop(world: World): void {
  "worklet";
  world.hopsAgain = world.phase === "fall" && Number.isFinite(world.landedAt);
  if (world.phase !== "sit") return;
  world.phase = "fall";
  world.fallSpeed = -HOP_SPEED;
  aim(world.sag, 0);
}

/** All of the fall goes into the line, and the line gives it back. */
function land(world: World): void {
  "worklet";
  const { sag, look, eyes, fallSpeed } = world;
  world.phase = "sit";
  aim(sag, REST);
  sag.speed += fallSpeed * GIVE;
  // Its eyes are loose in its head: a knock throws them, and they swing back.
  eyes.y.speed += Math.min(26, fallSpeed * 0.016);
  if (Number.isFinite(world.landedAt)) {
    world.cues.push("hop");
    if (world.hopsAgain) hop(world);
    return;
  }
  world.landedAt = world.t;
  aim(look.fill, 1);
  aim(look.glow, 1);
  aim(look.lamp, 0, { k: 20, c: 8.9 });
  world.cues.push("land");
}

function moveGaia(world: World, seconds: number): void {
  "worklet";
  const { gaia, sag } = world;
  for (const part of [gaia.x, gaia.y, gaia.d, gaia.show]) step(part, seconds);
  if (world.phase === "fall") {
    world.fallSpeed += GRAVITY * seconds;
    const next = gaia.y.now + world.fallSpeed * seconds;
    if (world.fallSpeed > 0 && next >= seatOf(world)) land(world);
    else put(gaia.y, next);
  }
  if (world.phase === "sit") {
    put(gaia.y, seatOf(world));
    world.squash = Math.max(-0.05, Math.min(0.11, (sag.now - REST) * 0.0042));
  } else
    world.squash =
      world.phase === "fall"
        ? -Math.min(0.06, Math.abs(world.fallSpeed) * 0.00005)
        : 0;
}

function moveEyes(world: World, seconds: number): void {
  "worklet";
  const { t, eyes, gaia, glance, landedAt } = world;
  let [x, y] = [0, 0];
  if (world.phase === "fall" && !Number.isFinite(landedAt)) y = 1;
  else if (t < landedAt + EYES_DOWN_S && t >= landedAt) y = 1;
  else if (glance && t < glance.until) {
    const [dx, dy] = [glance.x - gaia.x.now, glance.y - gaia.y.now];
    const far = Math.hypot(dx, dy) || 1;
    const reach = Math.min(1, far / (gaia.d.now * 1.5));
    x = (dx / far) * reach;
    y = (dy / far) * reach;
  }
  aim(eyes.x, x);
  aim(eyes.y, y);
  step(eyes.x, seconds);
  step(eyes.y, seconds);
}

export function dipWidth({ ball }: Layout): number {
  "worklet";
  return (112 * ball) / DESKTOP_BALL;
}

/** Where a point of the finished edge is now that something sits on it. */
function given(p: Point, world: World): Point {
  "worklet";
  const k = (p.x - world.gaia.x.now) / dipWidth(world.layout);
  const depth = 1 - smooth((p.y - world.boxY.now) / 150);
  return { x: p.x, y: p.y + world.sag.now * Math.exp(-k * k) * depth };
}

function moveLine(world: World, seconds: number): void {
  "worklet";
  const { t, word, layout, look } = world;
  const { from, width, height } = layout;
  const turned = (t - BEATS.leave) / (BEATS.closed - BEATS.leave);
  world.spark.alpha = 0;
  if (t < BEATS.write) {
    // Up and over in an arc, already leaning into the first stroke.
    const flown = eased((t - BEATS.lift) / (BEATS.write - BEATS.lift));
    const lift = Math.sin(flown * Math.PI) * height * 0.14;
    world.lamp = {
      x: from.x + (word[0].x - from.x) * flown,
      y: from.y + (word[0].y - from.y) * flown - lift,
    };
    world.spark = { ...world.lamp, alpha: smooth((t - 0.05) / 0.25) };
    return;
  }
  if (turned >= 1) {
    world.rim = 1 - 0.82 * smooth(look.fill.now * 1.1);
    // Only the glint still needs the points of the edge.
    const points =
      look.glint.now > 0.01
        ? edgePoints(boxOf(world), EDGE_RADIUS).map((p) => given(p, world))
        : [];
    world.line = { points, width: EDGE_WIDTH, alpha: 0 };
    return;
  }
  const stroke = WORD_SIZE.stroke * layout.word.scale;
  if (turned <= 0) {
    const wrote = clamp((t - BEATS.write) / (BEATS.written - BEATS.write));
    // Slower round the bends of the start and the end, like a hand.
    const done = clamp(wrote * wrote * (3 - 2 * wrote) * 0.72 + wrote * 0.28);
    const points = word.slice(0, Math.max(2, Math.round(done * POINTS)));
    const tip = points[points.length - 1];
    world.line = { points, width: stroke, alpha: 1 };
    world.lamp = tip;
    world.spark = {
      ...tip,
      alpha: 1 - smooth((t - BEATS.written) / 0.3),
    };
    return;
  }
  const edge = edgePoints(boxOf(world), EDGE_RADIUS);
  const points = word.map((p, i) => {
    // The start of the line leaves first and the rest is drawn after it.
    const k = eased((turned - (i / POINTS) * 0.34) / 0.66);
    const swing = Math.sin(k * Math.PI) * 46 * (1 - i / POINTS);
    return {
      x: p.x + (edge[i].x - p.x) * k,
      y: p.y + (edge[i].y - p.y) * k - swing,
    };
  });
  const thin = eased(turned);
  world.line = {
    points: relax(points, Math.round(11 * Math.sin(Math.PI * turned))),
    width: stroke * (1 - thin) + EDGE_WIDTH * thin,
    alpha: 1,
  };
  const chase = 1 - 0.94 ** (seconds * 60);
  const { y, h } = boxOf(world);
  world.lamp = {
    x: world.lamp.x + (width / 2 - world.lamp.x) * chase,
    y: world.lamp.y + (y + h * 0.4 - world.lamp.y) * chase,
  };
}

function tick(world: World, seconds: number): void {
  "worklet";
  const before = world.t;
  world.t += seconds;
  const times = beatTimes(world.layout);
  while (world.beat < times.length && world.t >= times[world.beat])
    playBeat(world, world.beat++);
  const { night, fill, glow, lamp, glint } = world.look;
  for (const part of [night, fill, glow, lamp, glint]) step(part, seconds);
  step(world.sag, seconds);
  step(world.boxY, seconds);
  step(world.boxH, seconds);
  step(world.tilt.x, seconds);
  step(world.tilt.y, seconds);
  moveGaia(world, seconds);
  moveEyes(world, seconds);
  const wordsAt = world.landedAt + WORDS_AFTER;
  if (before < wordsAt && world.t >= wordsAt) world.cues.push("words");
  const settlesAt = world.landedAt + SETTLES_AFTER;
  if (before < settlesAt && world.t >= settlesAt) world.cues.push("settled");
}

/** Let time pass. A long frame is played in short ones, so nothing is missed and the beats stay on the music's. */
export function advance(world: World, seconds: number): void {
  "worklet";
  let left = seconds;
  while (left > 0) {
    const slice = Math.min(left, FINEST_FRAME_S);
    tick(world, slice);
    left -= slice;
  }
  moveLine(world, seconds);
}

/** Go straight to a later moment, as it would have been; nothing on the way is announced. */
export function jumpTo(world: World, t: number): void {
  "worklet";
  if (t <= world.t) return;
  advance(world, t - world.t);
  world.cues = [];
}

/** How it all ends, without having been played: GAIA on the edge of a window full of light. */
export function finish(world: World): void {
  "worklet";
  const { layout, look, gaia, sag } = world;
  world.beat = beatTimes(layout).length;
  world.landedAt = BEATS.land;
  world.t = SETTLED;
  world.phase = "sit";
  for (const part of [look.night, look.fill, look.glow]) put(part, 1);
  put(look.lamp, 0);
  put(sag, REST);
  put(gaia.x, layout.width / 2);
  put(gaia.d, layout.ball);
  put(gaia.show, 1);
  put(gaia.y, seatOf(world));
  moveLine(world, 0);
}

/** Nobody has to sit through it. */
export function skip(world: World): boolean {
  "worklet";
  if (world.t >= SKIPS_TO) return false;
  jumpTo(world, SKIPS_TO);
  return true;
}

/** A hand is never quite still; less than this is not seen. */
const isLevel = ({ now, goal, speed }: Spring) => {
  "worklet";
  return Math.abs(goal - now) < 0.03 && Math.abs(speed) < 0.1;
};

/** The phone was tipped: the light goes along, and nothing else does. */
export function tip(world: World, { x, y }: Tilt): void {
  "worklet";
  aim(world.tilt.x, x);
  aim(world.tilt.y, y);
}

/** Whether nothing moves any more but the light in the glass. */
export function isCalm(world: World): boolean {
  "worklet";
  const { t, landedAt, phase, look, sag, tilt } = world;
  return (
    phase === "sit" &&
    isLevel(tilt.x) &&
    isLevel(tilt.y) &&
    t > landedAt + 3 &&
    look.glint.now < 0.01 &&
    look.glint.goal === 0 &&
    Math.abs(sag.speed) < 1
  );
}

/** A glint runs round the edge while something is being waited for. */
export function setWaiting(world: World, isWaiting: boolean): void {
  "worklet";
  aim(world.look.glint, isWaiting ? 1 : 0);
}

/** They touched the screen here, so GAIA looks. */
export function watch(world: World, at: Point): void {
  "worklet";
  glanceAt(world, at, TOUCH_GLANCE_S);
}

/** What is in the window grew or shrank; before the landing nobody can tell. */
export function refit(world: World, layout: Layout, isMoving: boolean): void {
  "worklet";
  world.layout = layout;
  const go = isMoving && Number.isFinite(world.landedAt) ? aim : put;
  go(world.boxY, layout.box.y);
  go(world.boxH, layout.box.h);
}
