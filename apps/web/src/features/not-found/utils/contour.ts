const POINTS = 18;

/** One height line of a hill: a smooth, closed, slightly uneven ring. */
export function contour(
  cx: number,
  cy: number,
  radius: number,
  phase: number,
): string {
  const points = Array.from({ length: POINTS }, (_, i) => {
    const a = (i / POINTS) * Math.PI * 2;
    const r =
      radius *
      (1 +
        0.1 * Math.sin(a * 2 + phase) +
        0.06 * Math.sin(a * 3 - phase * 1.7));
    return { x: cx + Math.cos(a) * r * 1.3, y: cy + Math.sin(a) * r };
  });
  const at = (i: number) => points[(i + POINTS) % POINTS];
  const pair = (x: number, y: number) => `${x.toFixed(1)} ${y.toFixed(1)}`;
  const curves = points.map((from, i) => {
    const before = at(i - 1);
    const to = at(i + 1);
    const after = at(i + 2);
    return `C${pair(from.x + (to.x - before.x) / 6, from.y + (to.y - before.y) / 6)} ${pair(to.x - (after.x - from.x) / 6, to.y - (after.y - from.y) / 6)} ${pair(to.x, to.y)}`;
  });
  return `M${pair(points[0].x, points[0].y)}${curves.join("")}Z`;
}
