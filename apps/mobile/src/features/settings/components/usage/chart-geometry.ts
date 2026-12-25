import { useResolveClassNames } from "uniwind";

export interface Point {
  x: number;
  y: number;
}

/** A line through the points, and the same closed down to a base to be filled. */
export function linePath(points: readonly Point[]): string {
  return points.map(({ x, y }, i) => `${i ? "L" : "M"}${x} ${y}`).join("");
}
export function areaPath(points: readonly Point[], base: number): string {
  const first = points[0];
  const last = points.at(-1);
  if (!first || !last) return "";
  return `${linePath(points)}L${last.x} ${base}L${first.x} ${base}Z`;
}

/** Tops an axis whose half is a round number too. */
const ROUND_TOPS = [2, 4, 6, 8, 10];

/** The lowest round number an axis can end at and still hold this value. */
export function axisTop(value: number): number {
  const scale = 10 ** Math.floor(Math.log10(Math.max(1, value)));
  const top = ROUND_TOPS.find((step) => step * scale >= value) ?? 10;
  return top * scale;
}

/** The theme's colours for a drawing, which takes no classes. */
export function usePlotColors() {
  const accent = useResolveClassNames("text-accent").color as string;
  const success = useResolveClassNames("text-success").color as string;
  const warning = useResolveClassNames("text-warning").color as string;
  const ink = useResolveClassNames("text-ink").color as string;
  const faint = useResolveClassNames("text-ink-faint").color as string;
  return { accent, success, warning, ink, faint };
}
