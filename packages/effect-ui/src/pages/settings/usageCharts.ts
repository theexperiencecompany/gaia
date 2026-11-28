/**
 * The SVG geometry the usage page's Recharts charts drew, without Recharts.
 *
 * Every function is a port of the calculation Recharts 2.15.4 runs for the
 * same props at the size the settings column gives each chart (a 672px
 * column with `p-5` cards):
 *
 * - `linear`, `pointPositions`, `bands` — `d3-scale`'s linear, point and band
 *   scales as `formatAxisMap` configures them.
 * - `niceTicks` — `recharts-scale`'s `getNiceTickValues`, which fixes a
 *   numeric axis' final domain.
 * - `axisTicks` — `getTicks` from `recharts/cartesian/getTicks`, including the
 *   `preserveEnd` culling and the last tick's nudge inside the chart box.
 * - `monotonePath`, `areaPath` — `d3-shape`'s `curveMonotoneX` line and area.
 * - `rectanglePath` — `getRectanglePath` from `recharts/shape/Rectangle`.
 * - `sectorPath` — `getSectorWithCorner` from `recharts/shape/Sector`, which
 *   the gauge's `RadialBar` draws.
 *
 * Recharts measures tick label widths in the DOM to decide which labels fit.
 * `textWidth` reproduces that measurement from Inter's advance widths, the
 * font the page renders in, so the geometry is exact and only the choice of
 * which labels fit is an estimate.
 */

export const CHART_COLORS = {
  healthy: "#30d158",
  near: "#fbbf24",
  hit: "#ff453a",
  accent: "#00bbff",
  tick: "#71717a",
  axisLabel: "#a1a1aa",
  reference: "#52525b",
  empty: "#27272a",
} as const;

/** Inter's advance width per em, from the font `next/font` serves. */
const INTER_ADVANCE: Readonly<Record<string, number>> = {
  " ": 0.2812,
  "-": 0.46,
  ".": 0.2881,
  ",": 0.2881,
  "/": 0.3604,
  ":": 0.2881,
  "0": 0.6309,
  "1": 0.4067,
  "2": 0.6099,
  "3": 0.6177,
  "4": 0.646,
  "5": 0.5933,
  "6": 0.6201,
  "7": 0.5659,
  "8": 0.6187,
  "9": 0.6201,
  a: 0.5615,
  b: 0.6123,
  c: 0.5713,
  d: 0.6123,
  e: 0.583,
  f: 0.3701,
  g: 0.6133,
  h: 0.5913,
  i: 0.2422,
  j: 0.2422,
  k: 0.5488,
  l: 0.2422,
  m: 0.876,
  n: 0.5908,
  o: 0.5996,
  p: 0.6123,
  q: 0.6123,
  r: 0.3765,
  s: 0.5278,
  t: 0.3271,
  u: 0.5913,
  v: 0.562,
  w: 0.8184,
  x: 0.5459,
  y: 0.562,
  z: 0.5522,
  A: 0.6899,
  B: 0.6543,
  C: 0.7305,
  D: 0.7217,
  E: 0.6011,
  F: 0.5903,
  G: 0.7461,
  H: 0.7432,
  I: 0.2686,
  J: 0.5708,
  K: 0.6719,
  L: 0.5654,
  M: 0.9033,
  N: 0.7534,
  O: 0.7646,
  P: 0.6387,
  Q: 0.7646,
  R: 0.6436,
  S: 0.6416,
  T: 0.6455,
  U: 0.7441,
  V: 0.6899,
  W: 0.9854,
  X: 0.6821,
  Y: 0.6787,
  Z: 0.6289,
};

/** `getStringSize(text, { fontSize })`'s width, from Inter's metrics. */
export const textWidth = (text: string, fontSize: number): number => {
  let em = 0;
  for (const character of text) em += INTER_ADVANCE[character] ?? 0.6;
  return em * fontSize;
};

/** The measurement span's height: the inherited `line-height: 1.5`. */
export const textHeight = (fontSize: number): number => fontSize * 1.5;

export type LinearScale = (value: number) => number;

/** `d3.scaleLinear().domain([a, b]).range([c, d])`. */
export const linear =
  (
    domain: readonly [number, number],
    range: readonly [number, number],
  ): LinearScale =>
  (value) => {
    const [d0, d1] = domain;
    const [r0, r1] = range;
    if (d1 === d0) return r0;
    const t = (value - d0) / (d1 - d0);
    return r0 * (1 - t) + r1 * t;
  };

/**
 * `d3.scalePoint()`'s positions: evenly spread from `start` to `end`, with a
 * single category centred in the range.
 */
export const pointPositions = (
  count: number,
  start: number,
  end: number,
): readonly number[] => {
  const step = (end - start) / Math.max(1, count - 1);
  const first = start + (end - start - step * (count - 1)) * 0.5;
  return Array.from({ length: count }, (_, index) => first + step * index);
};

/** `d3.scaleBand()` with no padding: each category's box start and width. */
export const bands = (
  count: number,
  start: number,
  end: number,
): { readonly starts: readonly number[]; readonly step: number } => {
  const step = (end - start) / Math.max(1, count);
  const first = start + (end - start - step * count) * 0.5;
  return {
    starts: Array.from({ length: count }, (_, index) => first + step * index),
    step,
  };
};

/** Recharts does this arithmetic in `decimal.js`; 15 digits is that result. */
const tidy = (value: number): number =>
  Number.isFinite(value) ? Number(value.toPrecision(15)) : value;

const digitCount = (value: number): number =>
  value === 0 ? 1 : Math.floor(Math.log10(Math.abs(value))) + 1;

const formatStep = (
  roughStep: number,
  allowDecimals: boolean,
  correction: number,
): number => {
  if (roughStep <= 0) return 0;
  const digits = digitCount(roughStep);
  const order = 10 ** digits;
  const ratioScale = digits !== 1 ? 0.05 : 0.1;
  const amended =
    (Math.ceil(roughStep / order / ratioScale) + correction) * ratioScale;
  const step = tidy(amended * order);
  return allowDecimals ? step : Math.ceil(step);
};

type Step = {
  readonly step: number;
  readonly tickMin: number;
  readonly tickMax: number;
};

const calculateStep = (
  min: number,
  max: number,
  tickCount: number,
  allowDecimals: boolean,
  correction = 0,
): Step => {
  if (!Number.isFinite((max - min) / (tickCount - 1))) {
    return { step: 0, tickMin: 0, tickMax: 0 };
  }
  const step = formatStep(
    (max - min) / (tickCount - 1),
    allowDecimals,
    correction,
  );
  const rawMiddle = min <= 0 && max >= 0 ? 0 : (min + max) / 2;
  const middle = tidy(rawMiddle - (rawMiddle % step));
  let belowCount = Math.ceil((middle - min) / step);
  let upCount = Math.ceil((max - middle) / step);
  const scaleCount = belowCount + upCount + 1;
  if (scaleCount > tickCount) {
    return calculateStep(min, max, tickCount, allowDecimals, correction + 1);
  }
  if (scaleCount < tickCount) {
    if (max > 0) upCount += tickCount - scaleCount;
    else belowCount += tickCount - scaleCount;
  }
  return {
    step,
    tickMin: tidy(middle - belowCount * step),
    tickMax: tidy(middle + upCount * step),
  };
};

const stepRange = (start: number, end: number, step: number): number[] => {
  const values: number[] = [];
  for (let value = start, guard = 0; value < end && guard < 100_000; guard++) {
    values.push(tidy(value));
    value += step;
  }
  return values;
};

/**
 * `getNiceTickValues(domain, tickCount)`: the ticks a numeric axis with an
 * `"auto"` domain renders, and the domain Recharts then fixes to them.
 */
export const niceTicks = (
  min: number,
  max: number,
  tickCount = 5,
  allowDecimals = true,
): readonly number[] => {
  const count = Math.max(tickCount, 2);
  const [low, high] = min > max ? [max, min] : [min, max];
  if (low === high) return [low];
  const { step, tickMin, tickMax } = calculateStep(
    low,
    high,
    count,
    allowDecimals,
  );
  return stepRange(tickMin, tickMax + step * 0.1, step);
};

export type AxisTick = {
  value: number;
  index: number;
  coordinate: number;
  tickCoord: number;
  shown: boolean;
};

const sign = (value: number): number => (value < 0 ? -1 : 1);

const isVisible = (
  direction: number,
  position: number,
  size: number,
  start: number,
  end: number,
): boolean => {
  if (
    direction * position < direction * start ||
    direction * position > direction * end
  ) {
    return false;
  }
  return (
    direction * (position - (direction * size) / 2 - start) >= 0 &&
    direction * (position + (direction * size) / 2 - end) <= 0
  );
};

/**
 * `getTicks` with `interval="preserveEnd"`: walk the ticks from the last one
 * backwards, keep the ones that fit the chart box with `minTickGap` between
 * them, and pull the last tick inside the box when its label overhangs.
 *
 * `sizeOf` returns the label's width (x) or height (y) in the chart's units,
 * and `box` is the whole chart's extent on that axis, as Recharts passes it.
 */
export const axisTicks = (options: {
  readonly values: readonly number[];
  readonly coordinates: readonly number[];
  readonly sizeOf: (index: number) => number;
  readonly minTickGap: number;
  readonly box: readonly [number, number];
  readonly axis: "x" | "y";
}): readonly AxisTick[] => {
  const { values, coordinates, sizeOf, minTickGap, box } = options;
  const count = coordinates.length;
  if (count === 0) return [];
  const direction = count >= 2 ? sign(coordinates[1]! - coordinates[0]!) : 1;
  const [start, end] = direction === 1 ? box : [box[1], box[0]];
  const ticks: AxisTick[] = coordinates.map((coordinate, index) => ({
    value: values[index]!,
    index,
    coordinate,
    tickCoord: coordinate,
    shown: false,
  }));
  let cursor = end;
  for (let index = count - 1; index >= 0; index--) {
    const tick = ticks[index]!;
    const size = sizeOf(index);
    if (index === count - 1) {
      const gap =
        direction * (tick.coordinate + (direction * size) / 2 - cursor);
      tick.tickCoord =
        gap > 0 ? tick.coordinate - gap * direction : tick.coordinate;
    }
    if (isVisible(direction, tick.tickCoord, size, start, cursor)) {
      cursor = tick.tickCoord - direction * (size / 2 + minTickGap);
      tick.shown = true;
    }
  }
  return ticks;
};

export type Point = { readonly x: number; readonly y: number };

type CurveState = {
  x0: number;
  x1: number;
  y0: number;
  y1: number;
  t0: number;
  count: number;
};

const slope3 = (state: CurveState, x2: number, y2: number): number => {
  const h0 = state.x1 - state.x0;
  const h1 = x2 - state.x1;
  const s0 = (state.y1 - state.y0) / (h0 || (h1 < 0 ? -0 : 0));
  const s1 = (y2 - state.y1) / (h1 || (h0 < 0 ? -0 : 0));
  const p = (s0 * h1 + s1 * h0) / (h0 + h1);
  return (
    (sign(s0) + sign(s1)) *
      Math.min(Math.abs(s0), Math.abs(s1), 0.5 * Math.abs(p)) || 0
  );
};

const slope2 = (state: CurveState, t: number): number => {
  const h = state.x1 - state.x0;
  return h ? ((3 * (state.y1 - state.y0)) / h - t) / 2 : t;
};

const bezier = (state: CurveState, t0: number, t1: number): string => {
  const dx = (state.x1 - state.x0) / 3;
  return `C${state.x0 + dx},${state.y0 + dx * t0},${state.x1 - dx},${state.y1 - dx * t1},${state.x1},${state.y1}`;
};

/**
 * `curveMonotoneX`, the curve every chart here asks for with `type="monotone"`.
 * `shape` selects which part of a path is drawn: `"standalone"` is a line (and
 * closes a single point, as `d3-shape` does), `"area"` is an area's top curve,
 * `"baseline"` is its closing curve along the baseline.
 */
export const monotonePath = (
  points: readonly Point[],
  shape: "standalone" | "area" | "baseline" = "standalone",
): string => {
  if (points.length === 0) return "";
  const state: CurveState = {
    x0: Number.NaN,
    x1: Number.NaN,
    y0: Number.NaN,
    y1: Number.NaN,
    t0: Number.NaN,
    count: 0,
  };
  const parts: string[] = [];
  for (const point of points) {
    const { x, y } = point;
    if (x === state.x1 && y === state.y1) continue;
    let t1 = Number.NaN;
    switch (state.count) {
      case 0:
        state.count = 1;
        parts.push(shape === "baseline" ? `L${x},${y}` : `M${x},${y}`);
        break;
      case 1:
        state.count = 2;
        break;
      case 2:
        state.count = 3;
        t1 = slope3(state, x, y);
        parts.push(bezier(state, slope2(state, t1), t1));
        break;
      default:
        t1 = slope3(state, x, y);
        parts.push(bezier(state, state.t0, t1));
        break;
    }
    state.x0 = state.x1;
    state.x1 = x;
    state.y0 = state.y1;
    state.y1 = y;
    state.t0 = t1;
  }
  if (state.count === 2) parts.push(`L${state.x1},${state.y1}`);
  else if (state.count === 3) {
    parts.push(bezier(state, state.t0, slope2(state, state.t0)));
  }
  if (shape === "baseline" || (shape === "standalone" && state.count === 1)) {
    parts.push("Z");
  }
  return parts.join("");
};

/**
 * The filled area above `baseline`, as `d3-shape`'s area generator emits it:
 * the top curve, a line to the baseline under the last point, the reversed
 * baseline curve, then close.
 */
export const areaPath = (
  points: readonly Point[],
  baseline: number,
): string => {
  if (points.length === 0) return "";
  const top = monotonePath(points, "area");
  const bottom = points.map((point) => ({ x: point.x, y: baseline })).reverse();
  return `${top}${monotonePath(bottom, "baseline")}`;
};

/**
 * `getRectanglePath` from `recharts/shape/Rectangle`: one radius for all four
 * corners, clamped to half the shorter side.
 */
export const rectanglePath = (
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
): string => {
  if (width === 0 || height === 0) return "";
  const maxRadius = Math.min(Math.abs(width) / 2, Math.abs(height) / 2);
  const ySign = height >= 0 ? 1 : -1;
  const xSign = width >= 0 ? 1 : -1;
  const clockWise =
    (height >= 0 && width >= 0) || (height < 0 && width < 0) ? 1 : 0;
  if (!(maxRadius > 0) || !(radius > 0)) {
    return `M${x},${y} h ${width} v ${height} h ${-width} Z`;
  }
  const r = Math.min(maxRadius, radius);
  return `M${x},${y + ySign * r} A${r},${r},0,0,${clockWise},${x + xSign * r},${y} L${x + width - xSign * r},${y} A${r},${r},0,0,${clockWise},${x + width},${y + ySign * r} L${x + width},${y + height - ySign * r} A${r},${r},0,0,${clockWise},${x + width - xSign * r},${y + height} L${x + xSign * r},${y + height} A${r},${r},0,0,${clockWise},${x},${y + height - ySign * r} Z`;
};

type SectorOptions = {
  readonly cx: number;
  readonly cy: number;
  readonly innerRadius: number;
  readonly outerRadius: number;
  readonly startAngle: number;
  readonly endAngle: number;
  readonly cornerRadius: number;
  readonly forceCornerRadius?: boolean;
};

const polar = (
  cx: number,
  cy: number,
  radius: number,
  angle: number,
): Point => ({
  x: cx + Math.cos((-Math.PI / 180) * angle) * radius,
  y: cy + Math.sin((-Math.PI / 180) * angle) * radius,
});

const tangent = (options: {
  readonly cx: number;
  readonly cy: number;
  readonly radius: number;
  readonly angle: number;
  readonly direction: number;
  readonly cornerRadius: number;
  readonly external?: boolean;
}): {
  readonly circleTangency: Point;
  readonly lineTangency: Point;
  readonly theta: number;
} => {
  const {
    cx,
    cy,
    radius,
    angle,
    direction,
    cornerRadius,
    external = false,
  } = options;
  const centerRadius = cornerRadius * (external ? 1 : -1) + radius;
  const theta = Math.asin(cornerRadius / centerRadius) / (Math.PI / 180);
  const centerAngle = angle + direction * theta;
  return {
    circleTangency: polar(cx, cy, radius, centerAngle),
    lineTangency: polar(
      cx,
      cy,
      centerRadius * Math.cos(theta * (Math.PI / 180)),
      angle,
    ),
    theta,
  };
};

const deltaAngle = (startAngle: number, endAngle: number): number => {
  const direction = sign(endAngle - startAngle);
  return direction * Math.min(Math.abs(endAngle - startAngle), 359.999);
};

const plainSector = (options: SectorOptions): string => {
  const { cx, cy, innerRadius, outerRadius, startAngle, endAngle } = options;
  const sweep = deltaAngle(startAngle, endAngle);
  const tempEndAngle = startAngle + sweep;
  const outerStart = polar(cx, cy, outerRadius, startAngle);
  const outerEnd = polar(cx, cy, outerRadius, tempEndAngle);
  let path = `M ${outerStart.x},${outerStart.y} A ${outerRadius},${outerRadius},0, ${Number(Math.abs(sweep) > 180)},${Number(startAngle > tempEndAngle)}, ${outerEnd.x},${outerEnd.y} `;
  if (innerRadius > 0) {
    const innerStart = polar(cx, cy, innerRadius, startAngle);
    const innerEnd = polar(cx, cy, innerRadius, tempEndAngle);
    path += `L ${innerEnd.x},${innerEnd.y} A ${innerRadius},${innerRadius},0, ${Number(Math.abs(sweep) > 180)},${Number(startAngle <= tempEndAngle)}, ${innerStart.x},${innerStart.y} Z`;
  } else {
    path += `L ${cx},${cy} Z`;
  }
  return path;
};

/**
 * `getSectorWithCorner` from `recharts/shape/Sector`: the gauge's rounded
 * annular arc. `null` is the zero-sweep sector Recharts skips.
 */
export const sectorPath = (options: SectorOptions): string | null => {
  const { cx, cy, innerRadius, outerRadius, startAngle, endAngle } = options;
  if (outerRadius < innerRadius || startAngle === endAngle) return null;
  const radiusGap = outerRadius - innerRadius;
  const cornerRadius =
    options.cornerRadius > 0
      ? Math.min(Math.min(radiusGap, options.cornerRadius), radiusGap / 2)
      : 0;
  if (!(cornerRadius > 0) || Math.abs(startAngle - endAngle) >= 360) {
    return plainSector(options);
  }

  const direction = sign(endAngle - startAngle);
  const outerStart = tangent({
    cx,
    cy,
    radius: outerRadius,
    angle: startAngle,
    direction,
    cornerRadius,
  });
  const outerEnd = tangent({
    cx,
    cy,
    radius: outerRadius,
    angle: endAngle,
    direction: -direction,
    cornerRadius,
  });
  const outerArcAngle =
    Math.abs(startAngle - endAngle) - outerStart.theta - outerEnd.theta;
  if (outerArcAngle < 0) {
    if (options.forceCornerRadius === true) {
      return `M ${outerStart.lineTangency.x},${outerStart.lineTangency.y} a${cornerRadius},${cornerRadius},0,0,1,${cornerRadius * 2},0 a${cornerRadius},${cornerRadius},0,0,1,${-cornerRadius * 2},0 `;
    }
    return plainSector(options);
  }

  const sweepFlag = Number(direction < 0);
  const path = `M ${outerStart.lineTangency.x},${outerStart.lineTangency.y} A${cornerRadius},${cornerRadius},0,0,${sweepFlag},${outerStart.circleTangency.x},${outerStart.circleTangency.y} A${outerRadius},${outerRadius},0,${Number(outerArcAngle > 180)},${sweepFlag},${outerEnd.circleTangency.x},${outerEnd.circleTangency.y} A${cornerRadius},${cornerRadius},0,0,${sweepFlag},${outerEnd.lineTangency.x},${outerEnd.lineTangency.y} `;

  if (innerRadius > 0) {
    const innerStart = tangent({
      cx,
      cy,
      radius: innerRadius,
      angle: startAngle,
      direction,
      cornerRadius,
      external: true,
    });
    const innerEnd = tangent({
      cx,
      cy,
      radius: innerRadius,
      angle: endAngle,
      direction: -direction,
      cornerRadius,
      external: true,
    });
    const innerArcAngle =
      Math.abs(startAngle - endAngle) - innerStart.theta - innerEnd.theta;
    if (innerArcAngle < 0 && cornerRadius === 0) return `${path}L${cx},${cy}Z`;
    return `${path}L${innerEnd.lineTangency.x},${innerEnd.lineTangency.y} A${cornerRadius},${cornerRadius},0,0,${sweepFlag},${innerEnd.circleTangency.x},${innerEnd.circleTangency.y} A${innerRadius},${innerRadius},0,${Number(innerArcAngle > 180)},${Number(direction > 0)},${innerStart.circleTangency.x},${innerStart.circleTangency.y} A${cornerRadius},${cornerRadius},0,0,${sweepFlag},${innerStart.lineTangency.x},${innerStart.lineTangency.y}Z`;
  }
  return `${path}L${cx},${cy}Z`;
};
