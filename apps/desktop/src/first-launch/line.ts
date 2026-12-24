import type { Point } from "./stage";

/** "hi" in one stroke, 400 units wide on a baseline at 300. The dot is missing: it is GAIA. */
export const WORD = {
  path: "M 8 262 C 74 250 130 196 150 126 C 164 76 150 40 126 44 C 98 49 94 112 94 178 C 93 222 87 254 92 277 C 98 302 119 301 124 275 C 132 230 148 198 175 198 C 202 198 202 226 197 252 C 192 280 196 300 218 299 C 246 297 264 262 274 226 C 279 205 296 208 293 228 C 289 249 277 264 278 280 C 277 302 302 303 322 288 C 344 272 362 250 378 226",
  dot: { x: 291, y: 122 },
  width: 400,
  middle: 178,
};
/** Points a line is made of; the word and the window's edge have the same number. */
export const POINTS = 320;

/** Evenly spaced points along a path. */
export function along(d: string, place: (p: Point) => Point): Point[] {
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", d);
  const length = path.getTotalLength();
  return Array.from({ length: POINTS }, (_, i) =>
    place(path.getPointAtLength((length * i) / (POINTS - 1))),
  );
}

/** Let the line go slack: each point settles between its neighbours, `reach` to each side. */
export function relax(points: Point[], reach: number): Point[] {
  if (reach < 1) return points;
  return points.map((_, i) => {
    const near = points.slice(Math.max(0, i - reach), i + reach + 1);
    const sum = near.reduce((a, b) => ({ x: a.x + b.x, y: a.y + b.y }), {
      x: 0,
      y: 0,
    });
    return { x: sum.x / near.length, y: sum.y / near.length };
  });
}

/** The 2D canvas the line of light is drawn on. */
export class Pen {
  private readonly sharpness = Math.min(2, devicePixelRatio);
  private readonly pen: CanvasRenderingContext2D;
  private ink: string | CanvasGradient = "#fff";

  constructor(private readonly canvas: HTMLCanvasElement) {
    const pen = canvas.getContext("2d");
    if (!pen) throw new Error("No 2D canvas");
    this.pen = pen;
  }

  /** Fill the page, with ink that runs from one end of the word to the other. */
  fit(word: { from: Point; to: Point }): void {
    const { canvas, pen } = this;
    canvas.width = innerWidth * this.sharpness;
    canvas.height = innerHeight * this.sharpness;
    pen.scale(this.sharpness, this.sharpness);
    pen.lineCap = "round";
    pen.lineJoin = "round";
    const ink = pen.createLinearGradient(
      word.from.x,
      word.from.y,
      word.to.x,
      word.to.y,
    );
    ink.addColorStop(0, "#fff");
    ink.addColorStop(0.5, "#c4f4ff");
    ink.addColorStop(1, "#29b6ff");
    this.ink = ink;
  }

  clear(): void {
    this.pen.clearRect(0, 0, this.canvas.width, this.canvas.height);
  }

  private trace(points: Point[]): void {
    const [first, ...rest] = points;
    if (!first) return;
    this.pen.beginPath();
    this.pen.moveTo(first.x, first.y);
    rest.forEach((point, i) => {
      const next = rest[i + 1] ?? point;
      this.pen.quadraticCurveTo(
        point.x,
        point.y,
        (point.x + next.x) / 2,
        (point.y + next.y) / 2,
      );
    });
  }

  /** The line: a bright core, with GAIA's blues round it. */
  stroke(points: Point[], width: number, alpha: number): void {
    if (alpha <= 0.004 || points.length < 2) return;
    const layers = [
      [width * 1.15, "#1583c7", 34, 0.5],
      [width * 1.05, "#29b6ff", 12, 0.55],
      [width, this.ink, 0, 1],
    ] as const;
    this.trace(points);
    for (const [wide, colour, blur, strength] of layers) {
      this.pen.globalAlpha = alpha * strength;
      this.pen.shadowColor = "#1a9be6";
      this.pen.shadowBlur = blur * this.sharpness;
      this.pen.strokeStyle = colour;
      this.pen.lineWidth = wide;
      this.pen.stroke();
    }
    this.pen.shadowBlur = 0;
    this.pen.globalAlpha = 1;
  }

  /** A point of light, where the line is being written or something is going round it. */
  spark(at: Point | undefined, alpha: number, size = 54): void {
    if (!at || alpha <= 0.01) return;
    const glow = this.pen.createRadialGradient(at.x, at.y, 0, at.x, at.y, size);
    const stops = [
      [0, "#fff"],
      [0.09, "#eafbff"],
      [0.17, "#7fe2ffaa"],
      [0.5, "#1583c740"],
      [1, "#1583c700"],
    ] as const;
    for (const [stop, colour] of stops) glow.addColorStop(stop, colour);
    this.pen.globalAlpha = Math.min(1, alpha);
    this.pen.fillStyle = glow;
    this.pen.fillRect(at.x - size, at.y - size, size * 2, size * 2);
    this.pen.globalAlpha = 1;
  }
}
