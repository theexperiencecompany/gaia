import { wakeMascot } from "./mascot";
import type { Activity, MascotFiles, MascotHandle } from "./mascot.types";
import { FEEL, type Feel, Springs } from "./spring";

/** The animated file's canvas, and the ball drawn in it. */
const CANVAS = { width: 720, height: 790 };
const BALL = { x: 360, y: 480, diameter: 400 };
/** Never drawn smaller than this, only shown smaller. */
const SMALLEST_PX = 110;
/** Quick taps in a row make the animated file spin; this many still do not. */
const MOST_TAPS = 5;
const TAP_RUN_MS = 1600;

type Place = Partial<Record<"x" | "y" | "d" | "show", number>>;
type Mood = NonNullable<Activity["mood"]>;

/** GAIA, anywhere on the screen at any size: x and y are the middle of the ball, d its width. */
export class Gaia {
  readonly at = new Springs({ x: 0, y: 0, d: 200, show: 0 }, FEEL.travel);
  /** Pressed flat, above 0, or stretched tall, below it. Its foot stays where it is. */
  squash = 0;
  onTouch: (() => void) | null = null;

  private mascot: MascotHandle | null = null;
  private drawnAt = 0;
  private resting: Activity = { state: "idle" };
  private shown: Activity = this.resting;
  private feeling: Mood | null = null;
  private acting = 0;
  private flinch = 0;
  private readonly eyes = new Springs({ x: 0, y: 0 }, FEEL.travel);
  private held: { x: number; y: number } | null = null;
  private glance: { x: number; y: number; until: number } | null = null;
  private pointer: { x: number; y: number } | null = null;
  private taps: number[] = [];

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly files: MascotFiles,
    private readonly signal: AbortSignal,
  ) {
    addEventListener(
      "pointermove",
      (event) => {
        this.pointer = { x: event.clientX, y: event.clientY };
      },
      { signal },
    );
    addEventListener("pointerdown", (event) => this.tapped(event), { signal });
    addEventListener(
      "pointerup",
      (event) => this.mascot?.touch("mouseup", event),
      { signal },
    );
  }

  private tapped(event: PointerEvent): void {
    const x = event.clientX - this.at.get("x");
    const y = event.clientY - this.at.get("y");
    if (Math.hypot(x, y) >= this.at.get("d") / 2) return;
    const now = performance.now();
    this.taps = this.taps.filter((at) => now - at < TAP_RUN_MS);
    if (this.taps.length < MOST_TAPS) {
      this.taps.push(now);
      this.mascot?.touch("mousedown", event);
    }
    this.onTouch?.();
  }

  async wake(): Promise<void> {
    this.sizeFor(200);
    const mascot = await wakeMascot(this.canvas, this.files);
    this.signal.addEventListener("abort", mascot.sleep);
    if (this.signal.aborted) mascot.sleep();
    this.mascot = mascot;
    this.show(this.resting);
  }

  /** Draw it for a size it is about to have, before it is seen. */
  ready(d: number): void {
    this.sizeFor(Math.max(SMALLEST_PX, d));
    // It measures the canvas as shown, so it must not be shown scaled.
    this.canvas.style.transform = "none";
    this.mascot?.resize();
  }

  private sizeFor(d: number): void {
    const scale = d / BALL.diameter;
    this.drawnAt = d;
    this.canvas.style.width = `${CANVAS.width * scale}px`;
    this.canvas.style.height = `${CANVAS.height * scale}px`;
    this.canvas.style.transformOrigin = `${BALL.x * scale}px ${BALL.y * scale}px`;
  }

  to(goal: Place, feel?: Feel): void {
    this.at.to(goal, feel);
  }

  private show(activity: Activity): void {
    this.shown = activity;
    this.mascot?.act(
      this.feeling ? { ...activity, mood: this.feeling } : activity,
    );
  }

  /** What it does until told otherwise. */
  rest(activity: Partial<Activity>): void {
    clearTimeout(this.acting);
    this.resting = { state: "idle", ...activity };
    this.show(this.resting);
  }

  /** Act something out, then go back to how it was. */
  act(activity: Partial<Activity>, ms: number): void {
    clearTimeout(this.acting);
    this.show({ state: "idle", ...activity });
    this.acting = window.setTimeout(() => this.show(this.resting), ms);
  }

  /** Something happens to it: its face goes through these, whatever it is doing and holding. */
  feel(...faces: [mood: Mood, ms: number][]): void {
    clearTimeout(this.flinch);
    const [face, ...rest] = faces;
    this.feeling = face?.[0] ?? null;
    this.show(this.shown);
    if (face)
      this.flinch = window.setTimeout(() => this.feel(...rest), face[1]);
  }

  /** Its eyes are loose in its head: a knock throws them, and they swing back. */
  jolt(y: number): void {
    this.eyes.kick("y", y);
  }

  /** Hold its eyes somewhere, each way from -1 to 1; null lets it look for itself. */
  look(at: { x: number; y: number } | null): void {
    this.held = at;
    if (at) this.eyes.to(at);
  }

  lookAt(x: number, y: number, ms: number): void {
    this.glance = { x, y, until: performance.now() + ms };
  }

  private moveEyes(seconds: number): void {
    if (this.glance && performance.now() > this.glance.until)
      this.glance = null;
    const target = this.glance ?? this.pointer;
    if (target && !this.held) {
      const x = target.x - this.at.get("x");
      const y = target.y - this.at.get("y");
      const far = Math.hypot(x, y) || 1;
      const reach = Math.min(1, far / (this.at.get("d") * 1.5));
      this.eyes.to({ x: (x / far) * reach, y: (y / far) * reach });
    }
    this.eyes.step(seconds);
    this.mascot?.lookTowards(this.eyes.get("x"), this.eyes.get("y"));
  }

  draw(seconds: number): void {
    this.at.step(seconds);
    const d = this.at.get("d");
    // Drawn again once it has stopped growing, so it is never soft.
    if (d / this.drawnAt > 1.04 && this.at.isStill("d", 1.5))
      this.ready(this.at.goal("d"));
    const scale = this.drawnAt / BALL.diameter;
    const x = this.at.get("x") - BALL.x * scale;
    const y = this.at.get("y") + (d / 2) * this.squash - BALL.y * scale;
    const size = d / this.drawnAt;
    const wide = Math.max(0.001, size * (1 + this.squash * 0.8));
    const tall = Math.max(0.001, size * (1 - this.squash));
    this.canvas.style.transform = `translate3d(${x}px,${y}px,0) scale(${wide},${tall})`;
    this.canvas.style.opacity = `${Math.min(1, Math.max(0, this.at.get("show")))}`;
    this.moveEyes(seconds);
  }
}
