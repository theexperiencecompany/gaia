/** The blanks after the collected stamps: how many cells, and how many cities the last one stands for. */
export interface StampSheet {
  blanks: number;
  /** Cities the last blank counts, shown as "+N"; null when each blank is one city. */
  lastCounts: number | null;
}

/**
 * Blanks only to finish the row the collected stamps end on, or one full row
 * when they end flush, never a partial row past that; the last blank carries
 * every city the sheet leaves out so the cells add up to the total.
 */
export function stampSheet(
  collected: number,
  total: number,
  columns: number,
): StampSheet {
  const remaining = Math.max(total - collected, 0);
  const openInRow = columns - (collected % columns);
  const blanks = Math.min(remaining, openInRow);
  const lastCounts = remaining - (blanks - 1);
  return {
    blanks,
    lastCounts: blanks > 0 && lastCounts > 1 ? lastCounts : null,
  };
}

/** The stamp art's canvas, so a blank has a collected stamp's proportions. */
export const STAMP_WIDTH = 600;
export const STAMP_HEIGHT = 850;
/** Distance between perforation holes, and each hole's radius, in stamp units: a real sheet's gauge at album size. */
const PERFORATION_PITCH = 75;
const PERFORATION_RADIUS = 20;

type Point = [number, number];

/**
 * A rectangle traced clockwise whose every edge is bitten by a row of
 * half-circle perforations, the outline of a stamp torn from its sheet.
 */
function perforatedOutline(width: number, height: number): string {
  const corners: Point[] = [
    [0, 0],
    [width, 0],
    [width, height],
    [0, height],
  ];
  const segments = corners.map(([fromX, fromY], index) => {
    const [toX, toY] = corners[(index + 1) % corners.length];
    const length = Math.hypot(toX - fromX, toY - fromY);
    const holes = Math.round(length / PERFORATION_PITCH);
    const stepX = (toX - fromX) / length;
    const stepY = (toY - fromY) / length;
    const bites = Array.from({ length: holes }, (_, hole) => {
      const along = (length / holes) * (hole + 0.5);
      const start = along - PERFORATION_RADIUS;
      const end = along + PERFORATION_RADIUS;
      return [
        `L ${fromX + stepX * start} ${fromY + stepY * start}`,
        // Sweep 0 on a clockwise trace bends each half-circle into the stamp.
        `A ${PERFORATION_RADIUS} ${PERFORATION_RADIUS} 0 0 0 ${fromX + stepX * end} ${fromY + stepY * end}`,
      ].join(" ");
    });
    return [...bites, `L ${toX} ${toY}`].join(" ");
  });
  return `M 0 0 ${segments.join(" ")} Z`;
}

/** A stamp's perforated silhouette, as an SVG path. */
export const STAMP_OUTLINE = perforatedOutline(STAMP_WIDTH, STAMP_HEIGHT);
