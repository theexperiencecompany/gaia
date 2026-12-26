import type { Node } from "@xyflow/react";

import type { StateCell } from "@/features/tasks/dev/flows/flow.types";
import { sizeOf } from "@/features/tasks/dev/flows/layout";
import {
  CELLS,
  DECISIONS,
  idOf,
  KINDS,
  STATES,
} from "@/features/tasks/dev/flows/states";

export type CellNode = Node<{ cell: StateCell; number?: number }, "cell">;
export type HeadNode = Node<{ title: string; isRow: boolean }, "head">;
export type StateNode = CellNode | HeadNode;

const HEAD_WIDTH = 340;
const GAP = 90;
const EMPTY = { width: 390, height: 300 };
/** What the verdict, the problem, the fix and the buttons take around a screen. */
const WORDS_HEIGHT = 330;

const sizeAround = ({ shows }: StateCell) => {
  const { width, height } = shows ? sizeOf(shows) : EMPTY;
  return { width, height: height + WORDS_HEIGHT };
};
const most = (cells: StateCell[], side: "width" | "height") =>
  Math.max(EMPTY[side], ...cells.map((cell) => sizeAround(cell)[side]));

/** The grid: each kind of ask is a row, each state it can be in a column. */
export function stateGrid(): StateNode[] {
  const numbers = new Map(
    DECISIONS.map((decision) => [idOf(decision), decision.number]),
  );
  const nodes: StateNode[] = [];
  const columns: Record<string, number> = {};
  let x = HEAD_WIDTH + GAP;
  for (const { id, title } of STATES) {
    columns[id] = x;
    nodes.push({
      id: `state/${id}`,
      type: "head",
      position: { x, y: 0 },
      data: { title, isRow: false },
    });
    x +=
      most(
        CELLS.filter(({ state }) => state === id),
        "width",
      ) + GAP;
  }
  let y = 160;
  for (const { id, title } of KINDS) {
    const row = CELLS.filter(({ kind }) => kind === id);
    nodes.push({
      id: `kind/${id}`,
      type: "head",
      position: { x: 0, y },
      data: { title, isRow: true },
      width: HEAD_WIDTH,
    });
    for (const cell of row)
      nodes.push({
        id: idOf(cell),
        type: "cell",
        position: { x: columns[cell.state], y },
        data: { cell, number: numbers.get(idOf(cell)) },
        width: sizeAround(cell).width,
      });
    y += most(row, "height") + GAP;
  }
  return nodes;
}
