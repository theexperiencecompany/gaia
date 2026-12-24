export interface Point {
  x: number;
  y: number;
}

export interface Box extends Point {
  w: number;
  h: number;
}

/** The word and the window's edge are each this many points, so one can turn into the other. */
export const POINTS = 320;

/** "hi" in one stroke of the pen, 400 units wide on a baseline at 300, as cubic curves. The dot is missing. */
const PEN_DOWN: Point = { x: 22, y: 262 };
const WORD: readonly (readonly [
  number,
  number,
  number,
  number,
  number,
  number,
])[] = [
  [74, 246, 146, 168, 158, 88],
  [164, 44, 138, 30, 124, 66],
  [104, 118, 98, 214, 94, 300],
  [100, 244, 128, 186, 164, 186],
  [194, 186, 190, 220, 184, 250],
  [178, 284, 186, 302, 210, 300],
  [242, 296, 262, 246, 274, 192],
  [268, 224, 258, 252, 258, 276],
  [258, 304, 288, 306, 312, 290],
  [336, 274, 354, 252, 372, 226],
];
/** Where the dot of the i goes, and how the word is measured, in the word's own units. */
export const DOT = { x: 286, y: 116, across: 58 };
export const WORD_SIZE = { width: 400, middle: 178, height: 300, stroke: 14 };
const CURVE_STEPS = 80;

/** The word as evenly spaced points, in its own units. */
export function wordPoints(): Point[] {
  const drawn: Point[] = [PEN_DOWN];
  let from = PEN_DOWN;
  for (const [ax, ay, bx, by, x, y] of WORD) {
    for (let i = 1; i <= CURVE_STEPS; i++) {
      const t = i / CURVE_STEPS;
      const u = 1 - t;
      const [p, q, r, s] = [u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t];
      drawn.push({
        x: p * from.x + q * ax + r * bx + s * x,
        y: p * from.y + q * ay + r * by + s * y,
      });
    }
    from = { x, y };
  }
  return evenly(drawn);
}

/** The same line in points the same distance apart. */
function evenly(line: readonly Point[]): Point[] {
  const reached = [0];
  for (let i = 1; i < line.length; i++)
    reached.push(
      reached[i - 1] +
        Math.hypot(line[i].x - line[i - 1].x, line[i].y - line[i - 1].y),
    );
  const long = reached[line.length - 1];
  let next = 1;
  return Array.from({ length: POINTS }, (_, i) => {
    const at = (long * i) / (POINTS - 1);
    while (next < line.length - 1 && reached[next] < at) next++;
    const [a, b] = [line[next - 1], line[next]];
    const k = (at - reached[next - 1]) / (reached[next] - reached[next - 1]);
    return { x: a.x + (b.x - a.x) * k, y: a.y + (b.y - a.y) * k };
  });
}

function round(cx: number, cy: number, r: number, angle: number): Point {
  "worklet";
  return { x: cx + r * Math.cos(angle), y: cy + r * Math.sin(angle) };
}

/** A window's edge, from the middle of its foot up the left side and round, the way the word was written. */
export function edgePoints({ x, y, w, h }: Box, r: number): Point[] {
  "worklet";
  const [half, side, top] = [w / 2 - r, h - 2 * r, w - 2 * r];
  const corner = (Math.PI / 2) * r;
  const long = 2 * half + 2 * side + top + 4 * corner;
  const points: Point[] = [];
  for (let i = 0; i < POINTS; i++) {
    let at = (long * i) / (POINTS - 1);
    if (at <= half) {
      points.push({ x: x + w / 2 - at, y: y + h });
      continue;
    }
    at -= half;
    if (at <= corner) {
      points.push(round(x + r, y + h - r, r, Math.PI / 2 + at / r));
      continue;
    }
    at -= corner;
    if (at <= side) {
      points.push({ x, y: y + h - r - at });
      continue;
    }
    at -= side;
    if (at <= corner) {
      points.push(round(x + r, y + r, r, Math.PI + at / r));
      continue;
    }
    at -= corner;
    if (at <= top) {
      points.push({ x: x + r + at, y });
      continue;
    }
    at -= top;
    if (at <= corner) {
      points.push(round(x + w - r, y + r, r, -Math.PI / 2 + at / r));
      continue;
    }
    at -= corner;
    if (at <= side) {
      points.push({ x: x + w, y: y + r + at });
      continue;
    }
    at -= side;
    if (at <= corner) {
      points.push(round(x + w - r, y + h - r, r, at / r));
      continue;
    }
    points.push({ x: x + w - r - (at - corner), y: y + h });
  }
  return points;
}

/** Let the line go slack: each point settles between its neighbours, so no kink of the word survives the way. */
export function relax(points: Point[], reach: number): Point[] {
  "worklet";
  if (reach < 1) return points;
  let [x, y, n] = [0, 0, 0];
  for (let i = 0; i < Math.min(reach, points.length); i++) {
    x += points[i].x;
    y += points[i].y;
    n++;
  }
  const slack: Point[] = [];
  for (let i = 0; i < points.length; i++) {
    const next = points[i + reach];
    const gone = points[i - reach - 1];
    if (next) {
      x += next.x;
      y += next.y;
      n++;
    }
    if (gone) {
      x -= gone.x;
      y -= gone.y;
      n--;
    }
    slack.push({ x: x / n, y: y / n });
  }
  return slack;
}
