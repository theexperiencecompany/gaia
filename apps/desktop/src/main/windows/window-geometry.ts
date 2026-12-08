/**
 * Window Geometry Module
 *
 * Pure window-size math for the main window. Dependency-free on purpose:
 * anything importing Electron cannot be unit-tested on machines without the
 * Electron binary (e.g. Linux CI), so the Electron calls stay in `windows/main`.
 *
 * @module windows/window-geometry
 */

/** A work area with its screen origin — what `screen.getPrimaryDisplay().workArea` yields. */
interface WorkArea {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** Normal (restored) main-window size — the frame a restore lands on. */
const MAIN_NORMAL_WIDTH = 1400;
const MAIN_NORMAL_HEIGHT = 900;

/**
 * Resolve the normal main-window frame, centered in the work area.
 *
 * The window opens at this frame and then maximises, so a restore lands here.
 */
export function resolveNormalBounds(workArea: WorkArea): {
  x: number;
  y: number;
  width: number;
  height: number;
} {
  const width = Math.min(MAIN_NORMAL_WIDTH, workArea.width);
  const height = Math.min(MAIN_NORMAL_HEIGHT, workArea.height);
  return {
    width,
    height,
    x: Math.round(workArea.x + Math.max(0, (workArea.width - width) / 2)),
    y: Math.round(workArea.y + Math.max(0, (workArea.height - height) / 2)),
  };
}
