/**
 * One line of light, start to finish. It lifts off where they clicked, writes
 * "hi", and the dot of the i is GAIA. Then it lets go of the word and runs round
 * to become a window. GAIA drops onto it, and glass spreads from there.
 */

import type { Gaia } from "./gaia";
import { along, Pen, POINTS, relax, WORD } from "./line";
import { type Box, Room } from "./room";
import { FEEL, Springs } from "./spring";
import { Clock, clamp, type Point, type Stage, smooth } from "./stage";
import type { Wallpaper } from "./wallpaper";

const WINDOW = { w: 640, h: 400, radius: 34 };
/** What a phone's screen keeps on each side of the window. */
const MARGIN_PX = 14;
const BALL_PX = 172;
/** The beats, in seconds; the music is written to them. */
const BEATS = {
  lift: 0.2,
  write: 0.8,
  written: 2.85,
  dot: 3.2,
  eyes: 4.0,
  leave: 4.8,
  closed: 5.95,
  land: 6.4,
};
/** A click skips to just before the landing, which is worth seeing. */
export const SKIP_TO_MS = BEATS.land * 1000 - 620;
const GRAVITY = 3900;
/** How far the edge gives under GAIA at rest, and how wide the dip is. */
const SAG_PX = 7;
const DIP_PX = 112;
/** How far the desktop is gone, dark and out of focus, once the window is there. */
const ROOM = { night: 0.94, haze: 0.55 };
const EDGE_PX = 2.2;

const eased = (value: number) => {
  const t = clamp(value);
  return t < 0.5 ? 8 * t ** 4 : 1 - (-2 * t + 2) ** 4 / 2;
};

/** The pair is what sits in the middle of the screen, so the window alone is a little low. */
function windowBox(): Box {
  const { h } = WINDOW;
  const w = Math.min(WINDOW.w, innerWidth - 2 * MARGIN_PX);
  return {
    x: (innerWidth - w) / 2,
    y: Math.max(BALL_PX + 14, (innerHeight - h + BALL_PX) / 2 - 6),
    w,
    h,
  };
}

/** The window's edge, from the middle of its foot, clockwise: nothing of the word has to cross itself. */
function edgePath({ x, y, w, h }: Box): string {
  const r = WINDOW.radius;
  const arc = (toX: number, toY: number) => `A ${r} ${r} 0 0 1 ${toX} ${toY}`;
  return [
    `M ${x + w / 2} ${y + h} H ${x + r} ${arc(x, y + h - r)}`,
    `V ${y + r} ${arc(x + r, y)} H ${x + w - r} ${arc(x + w, y + r)}`,
    `V ${y + h - r} ${arc(x + w - r, y + h)} H ${x + w / 2}`,
  ].join(" ");
}

export class Opening {
  readonly clock = new Clock();
  private box = windowBox();
  private scale = 1;
  private word: Point[] = [];
  private edge: Point[] = [];
  private readonly gaia: Gaia;
  private readonly pen: Pen;
  private readonly room: Room;
  private readonly look: Springs<
    "show" | "night" | "haze" | "fill" | "glow" | "lamp" | "glint"
  >;
  /** The line under GAIA: how far it gives, and how lively it is about it. */
  private readonly string = new Springs({ sag: 0 }, { k: 330, c: 9.5 });
  private phase: "free" | "fall" | "sit" = "free";
  private speed = 0;
  private landings = 0;
  /** How far the line has been reeled in, from 0 to 1; null while it is out. */
  private reel: number | null = null;
  private lamp: Point;
  private last = performance.now();
  private isOver = false;

  constructor(
    private readonly stage: Stage,
    private readonly from: Point,
    private readonly wallpaper: Wallpaper,
  ) {
    this.gaia = stage.gaia;
    this.pen = new Pen(stage.pen);
    this.room = new Room(stage.room, wallpaper);
    this.fit();
    this.lamp = { ...from };
    // A stand-in picture must never be seen for what it is: go straight to dark.
    const dark = wallpaper.isReal ? 0 : 1;
    this.look = new Springs(
      { show: 0, night: dark, haze: dark, fill: 0, glow: 0, lamp: 0, glint: 0 },
      FEEL.soft,
    );
  }

  /** Lay everything out for the page's size, now and whenever it changes. */
  fit(): void {
    this.box = windowBox();
    this.scale = Math.min(innerHeight * 0.46, innerWidth * 0.36) / WORD.width;
    this.word = along(WORD.path, (p) => this.put(p));
    this.edge = along(edgePath(this.box), (p) => p);
    this.room.fit();
    this.pen.fit({
      from: this.put({ x: 0, y: 0 }),
      to: this.put({ x: WORD.width, y: 300 }),
    });
    this.stage.root.style.setProperty("--top", `${this.box.y}px`);
    if (this.phase === "sit")
      this.gaia.at.set({ x: this.box.x + this.box.w / 2, y: this.seat() });
  }

  private put(p: Point): Point {
    const { scale } = this;
    return {
      x: (innerWidth - WORD.width * scale) / 2 + p.x * scale,
      y: innerHeight / 2 + (p.y - WORD.middle) * scale,
    };
  }

  /** Whether a click can still save them any time. */
  canSkip(): boolean {
    return this.clock.ms() < SKIP_TO_MS - 80;
  }

  /** Plays to the landing. */
  async play(): Promise<void> {
    const { clock, box } = this;
    this.look.to({ show: 1, lamp: 1 }, FEEL.travel);
    this.look.to({ night: 1, haze: 1 }, { k: 15, c: 7.7 });
    this.frame();

    this.gaia.ready(BALL_PX);
    const middle = box.x + box.w / 2;
    const high = Math.max(BALL_PX * 0.55, box.y - BALL_PX * 1.35);
    if (clock.ms() < BEATS.leave * 1000) {
      await this.dotTheI();
      // Up out of the way as the line leaves from under it, watching it go round.
      await clock.until(BEATS.leave * 1000 + 60);
      this.gaia.to({ x: middle, y: high, d: BALL_PX }, { k: 44, c: 12.2 });
      this.gaia.lookAt(box.x, box.y + box.h, 500);
      await clock.wait(480);
      this.gaia.lookAt(box.x + box.w, box.y + 40, 600);
    } else {
      this.gaia.at.set({ x: middle, y: high, d: BALL_PX, show: 0 });
      this.gaia.to({ show: 1 }, FEEL.snap);
    }

    // Let go at the one moment that has it land on the beat.
    const drop = box.y + 3 - BALL_PX / 2 - high;
    await clock.until(
      BEATS.land * 1000 - Math.sqrt((2 * drop) / GRAVITY) * 1000,
    );
    this.gaia.at.set({ x: middle, y: high, d: BALL_PX });
    this.speed = 0;
    this.phase = "fall";
    this.gaia.look({ x: 0, y: 1 });
    this.gaia.feel(["surprised", 1500]);
    await clock.until(BEATS.land * 1000 + 130);
  }

  /** Be as it all is once GAIA has landed, for a page that already showed the window. */
  settle(): void {
    const { box, look } = this;
    this.clock.skipTo(BEATS.land * 1000);
    look.set({ show: 1, fill: 1, glow: 1, lamp: 0, ...ROOM });
    this.string.set({ sag: SAG_PX });
    this.phase = "sit";
    this.gaia.ready(BALL_PX);
    this.gaia.at.set({ x: box.x + box.w / 2, d: BALL_PX, show: 1 });
    this.last = performance.now();
    this.frame();
  }

  /** GAIA drops in as the dot of the i, and opens its eyes. */
  private async dotTheI(): Promise<void> {
    const { clock, scale } = this;
    const dot = this.put(WORD.dot);
    const small = 58 * scale;
    this.gaia.rest({ mood: "shut" });
    this.gaia.at.set({
      x: dot.x,
      y: dot.y - 120 * scale,
      d: small * 0.6,
      show: 0,
    });
    await clock.until(BEATS.dot * 1000 - 170);
    this.gaia.to({ show: 1 }, FEEL.snap);
    this.gaia.to({ y: dot.y, d: small }, { k: 260, c: 18 });
    await clock.until(BEATS.eyes * 1000);
    this.gaia.rest({ mood: "neutral" });
    this.gaia.at.kick("d", 180 * scale);
    await clock.wait(330);
    this.gaia.act({ mood: "beam" }, 700);
  }

  /** It feels it: eyes screwed up and thrown down, then wide open at the glass it just lit. */
  private land(): void {
    this.gaia.jolt(Math.min(26, this.speed * 0.016));
    this.landings += 1;
    if (this.landings > 1) {
      this.gaia.feel(["squint", 170]);
      return;
    }
    this.gaia.look({ x: 0, y: 1 });
    this.gaia.feel(["shut", 190], ["surprised", 520], ["beam", 900]);
    setTimeout(() => this.gaia.look(null), 560);
  }

  private fall(seconds: number): void {
    const rest = this.seat();
    if (this.phase === "fall") {
      this.speed += GRAVITY * seconds;
      const next = this.gaia.at.get("y") + this.speed * seconds;
      this.gaia.squash = -Math.min(0.06, Math.abs(this.speed) * 0.00005);
      if (this.speed <= 0 || next < rest) {
        this.gaia.at.set({ y: next });
        return;
      }
      // All of its speed goes into the line, and the line gives it back.
      this.phase = "sit";
      this.string.to({ sag: SAG_PX });
      this.string.kick("sag", this.speed * 0.42);
      this.look.to({ fill: 1, glow: 1, lamp: 0 }, { k: 20, c: 8.9 });
      this.look.to(ROOM, { k: 7, c: 5.3 });
      this.land();
    }
    if (this.phase === "sit") {
      this.gaia.at.set({ y: rest });
      const give = (this.string.get("sag") - SAG_PX) * 0.0042;
      this.gaia.squash = Math.max(-0.05, Math.min(0.11, give));
    }
  }

  private seat(): number {
    return this.box.y + this.string.get("sag") - this.gaia.at.get("d") / 2 + 3;
  }

  private readonly frame = (): void => {
    if (this.isOver || this.stage.signal.aborted) return;
    const now = performance.now();
    const seconds = Math.min(0.04, (now - this.last) / 1000);
    this.last = now;
    this.look.step(seconds);
    this.string.step(seconds);
    this.fall(seconds);
    this.gaia.draw(seconds);
    const t = this.clock.ms() / 1000;
    this.pen.clear();
    if (t < BEATS.write) this.drawSpark(t);
    else if (t < BEATS.closed) this.drawWord(t);
    else this.drawEdge(t, seconds);
    this.drawRoom(t);
    requestAnimationFrame(this.frame);
  };

  /** Up and over in an arc, already leaning into the first stroke. */
  private drawSpark(t: number): void {
    const start = this.word[0] ?? this.from;
    const flown = eased((t - BEATS.lift) / (BEATS.write - BEATS.lift));
    const lift = Math.sin(flown * Math.PI) * innerHeight * 0.14;
    this.lamp = {
      x: this.from.x + (start.x - this.from.x) * flown,
      y: this.from.y + (start.y - this.from.y) * flown - lift,
    };
    this.pen.spark(this.lamp, smooth((t - 0.05) / 0.25));
  }

  private drawWord(t: number): void {
    const { box, scale } = this;
    const turned = (t - BEATS.leave) / (BEATS.closed - BEATS.leave);
    if (turned <= 0) {
      const wrote = clamp((t - BEATS.write) / (BEATS.written - BEATS.write));
      // Slower into and out of the word, as a hand is.
      const u = wrote * wrote * (3 - 2 * wrote) * 0.72 + wrote * 0.28;
      const points = this.word.slice(0, Math.max(2, Math.round(u * POINTS)));
      this.pen.stroke(points, 14 * scale, 1);
      this.lamp = points.at(-1) ?? this.lamp;
      this.pen.spark(this.lamp, 1 - smooth((t - BEATS.written) / 0.3));
      return;
    }
    const points = this.word.map((p, i) => {
      // The start of the line leaves first and the rest is drawn after it.
      const k = eased((turned - (i / POINTS) * 0.34) / 0.66);
      const goal = this.edge[i] ?? p;
      const swing = Math.sin(k * Math.PI) * 46 * (1 - i / POINTS);
      return {
        x: p.x + (goal.x - p.x) * k,
        y: p.y + (goal.y - p.y) * k - swing,
      };
    });
    const slack = Math.round(11 * Math.sin(Math.PI * turned));
    const thin = eased(turned);
    const width = 14 * scale * (1 - thin) + EDGE_PX * thin;
    this.pen.stroke(relax(points, slack), width, 1);
    this.lamp = {
      x: this.lamp.x + (box.x + box.w / 2 - this.lamp.x) * 0.06,
      y: this.lamp.y + (box.y + box.h * 0.4 - this.lamp.y) * 0.06,
    };
  }

  /** The line itself is the window's edge until the glass has a rim of its own. */
  private drawEdge(t: number, seconds: number): void {
    const drawn = this.edge.map((p) => this.given(p));
    if (this.reel === null) {
      const alpha = 1 - 0.82 * smooth(this.look.get("fill") * 1.1);
      this.pen.stroke(drawn, EDGE_PX, alpha);
    } else {
      // Drawn in from the foot, both ways at once, to where GAIA sits.
      this.reel = Math.min(1, this.reel + seconds / 0.62);
      const cut = Math.round(eased(this.reel) * (POINTS / 2 - 2));
      const alpha = 1 - smooth((this.reel - 0.86) / 0.14);
      this.pen.stroke(
        drawn.slice(cut, POINTS - cut),
        EDGE_PX + 1.6 * this.reel,
        alpha,
      );
    }
    const glint = this.look.get("glint");
    if (glint <= 0.01) return;
    for (let i = 0; i < 26; i++) {
      const at = (((t * 0.42 - i * 0.0042) % 1) + 1) % 1;
      const fade = (1 - i / 26) ** 2 * (i ? 0.3 : 1);
      const point = drawn[Math.floor(at * (POINTS - 1))];
      this.pen.spark(point, glint * fade, i ? 20 : 40);
    }
  }

  /** Where a point of the finished edge is now that something sits on it. */
  private given(p: Point): Point {
    const k = (p.x - this.gaia.at.get("x")) / DIP_PX;
    const near = 1 - smooth((p.y - this.box.y) / 150);
    return {
      x: p.x,
      y: p.y + this.string.get("sag") * Math.exp(-k * k) * near,
    };
  }

  private drawRoom(t: number): void {
    const { look, box } = this;
    const power = t < BEATS.write ? smooth(t / BEATS.write) * 0.7 : 1;
    this.room.draw(t, {
      show: clamp(look.get("show")),
      night: clamp(look.get("night")),
      haze: clamp(look.get("haze")),
      fill: clamp(look.get("fill")),
      glow: Math.max(0, look.get("glow")),
      sag: this.string.get("sag"),
      radius: WINDOW.radius,
      box,
      orb: {
        x: this.gaia.at.get("x"),
        y: this.gaia.at.get("y"),
        r: this.gaia.at.get("d") / 2,
      },
      lamp: { ...this.lamp, power: clamp(look.get("lamp")) * power },
    });
  }

  /** A glint runs round the edge while something is being waited for. */
  wait(isWaiting: boolean): void {
    this.look.to({ glint: isWaiting ? 1 : 0 }, FEEL.soft);
  }

  hop(speed: number): void {
    if (this.phase !== "sit") return;
    this.phase = "fall";
    this.speed = -speed;
    this.string.to({ sag: 0 });
  }

  /** GAIA reels the line back in and takes it along to its new home; the desktop comes back. */
  async leaveFor(home: Point): Promise<void> {
    const { clock, look } = this;
    look.to({ glint: 0, fill: 0 }, { k: 60, c: 15 });
    await clock.wait(120);
    this.reel = 0;
    await clock.wait(520);
    this.phase = "free";
    this.gaia.squash = 0;
    this.string.to({ sag: 0 });
    look.to({ glow: 0 }, { k: 16, c: 8 });
    if (this.wallpaper.isReal) look.to({ night: 0, haze: 0 }, { k: 16, c: 8 });
    this.gaia.to({ ...home, d: 17 }, { k: 34, c: 11.2 });
    await clock.wait(700);
    look.to({ show: 0 }, FEEL.soft);
    await clock.wait(550);
    this.gaia.to({ show: 0 });
    await clock.wait(500);
    this.isOver = true;
  }
}
