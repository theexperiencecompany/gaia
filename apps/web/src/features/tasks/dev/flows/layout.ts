import { type Edge, MarkerType, type Node } from "@xyflow/react";

import type { Day, Moment, Shown } from "@/features/tasks/dev/flows/flow.types";

/** How wide each screen really is, so the board shows them at their true size next to each other. */
const WIDTHS: Record<Shown["on"], number> = {
  phone: 390,
  page: 860,
  row: 560,
  message: 390,
};
const HEIGHTS: Record<Shown["on"], number> = {
  phone: 1060,
  page: 1060,
  row: 400,
  message: 620,
};
const SILENT = { width: 390, height: 330 };
/** What one line of "what they do" and the note under it take. */
const STEP_HEIGHT = 56;
const NOTE_HEIGHT = 70;
const GAP_X = 170;
const GAP_Y = 80;
const DAY_GAP = 360;
const DAY_WIDTH = 460;

export type MomentNode = Node<{ dayId: string; moment: Moment }, "moment">;
export type DayNode = Node<{ day: Day }, "day">;
export type BoardNode = MomentNode | DayNode;

/** The room a screen needs on the board or in a frame of its own. */
export const sizeOf = ({ on }: Shown) => ({
  width: WIDTHS[on],
  height: HEIGHTS[on],
});

const widthOf = ({ shows }: Moment) =>
  shows ? WIDTHS[shows.on] : SILENT.width;

const heightOf = ({ shows, next = [] }: Moment) =>
  (shows ? HEIGHTS[shows.on] : SILENT.height) +
  next.length * STEP_HEIGHT +
  NOTE_HEIGHT;

/** A chain of moments that follow from one another, as columns from left to right. */
function columnsFrom(
  first: Moment,
  byId: ReadonlyMap<string, Moment>,
  seen: Set<string>,
): Moment[][] {
  const columns: Moment[][] = [];
  let column = [first];
  seen.add(first.id);
  while (column.length > 0) {
    columns.push(column);
    const after: Moment[] = [];
    for (const { to } of column.flatMap(({ next = [] }) => next)) {
      const moment = to ? byId.get(to) : undefined;
      if (!moment || seen.has(moment.id)) continue;
      seen.add(moment.id);
      after.push(moment);
    }
    column = after;
  }
  return columns;
}

/** One day as a lane read from left to right: who it is, then what happens; branches stand below each other. */
function lane(day: Day, top: number): { nodes: BoardNode[]; height: number } {
  const byId = new Map(day.moments.map((moment) => [moment.id, moment]));
  const led = new Set(
    day.moments.flatMap(({ next = [] }) => next.map(({ to }) => to)),
  );
  const seen = new Set<string>();
  const columns = day.moments
    .filter(({ id }) => !led.has(id))
    .flatMap((first) => columnsFrom(first, byId, seen));

  const nodes: BoardNode[] = [
    {
      id: day.id,
      type: "day",
      position: { x: 0, y: top },
      data: { day },
      width: DAY_WIDTH,
    },
  ];
  let x = DAY_WIDTH + GAP_X;
  let height = 0;
  for (const column of columns) {
    let y = top;
    for (const moment of column) {
      nodes.push({
        id: `${day.id}/${moment.id}`,
        type: "moment",
        position: { x, y },
        data: { dayId: day.id, moment },
        width: widthOf(moment),
      });
      y += heightOf(moment) + GAP_Y;
    }
    height = Math.max(height, y - top);
    x += Math.max(...column.map(widthOf)) + GAP_X;
  }
  return { nodes, height };
}

/** Every day under the other, with an arrow from each thing the user can do to what comes of it. */
export function boardOf(days: readonly Day[]): {
  nodes: BoardNode[];
  edges: Edge[];
} {
  const nodes: BoardNode[] = [];
  let top = 0;
  for (const day of days) {
    const { nodes: made, height } = lane(day, top);
    nodes.push(...made);
    top += height + DAY_GAP;
  }
  const edges = days.flatMap((day) =>
    day.moments.flatMap(({ id, next = [] }) =>
      next.flatMap(({ does, to }) =>
        to
          ? [
              {
                id: `${day.id}/${id}/${does}`,
                source: `${day.id}/${id}`,
                sourceHandle: does,
                target: `${day.id}/${to}`,
                markerEnd: { type: MarkerType.ArrowClosed },
              },
            ]
          : [],
      ),
    ),
  );
  return { nodes, edges };
}
