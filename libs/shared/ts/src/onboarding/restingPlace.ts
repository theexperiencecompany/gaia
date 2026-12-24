/** One row of the thread, measured from the top of its content. */
export interface Row {
  top: number;
  bottom: number;
  /** The view may start here: a bubble that belongs to what is being said. */
  canStart: boolean;
}

export interface RestingPlace {
  /** The top of the row the view starts at. */
  anchorTop: number;
  /** How much of the last row is left below `room`, to be scrolled to. */
  hidden: number;
}

/**
 * Where the thread rests: the highest row to start at that still lets everything after it
 * fit in `room`. When nothing does, the last row it may start at, so the question is whole
 * and the answers run on below.
 */
export function restingPlace(
  rows: readonly Row[],
  room: number,
): RestingPlace | null {
  const inOrder = [...rows].sort((a, b) => a.top - b.top);
  const starts = inOrder.filter(({ canStart }) => canStart);
  const end = Math.max(...inOrder.map(({ bottom }) => bottom));
  const anchor = starts.find(({ top }) => end - top <= room) ?? starts.at(-1);
  if (!anchor) return null;
  return {
    anchorTop: anchor.top,
    hidden: Math.max(0, end - anchor.top - room),
  };
}
