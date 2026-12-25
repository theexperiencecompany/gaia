import type { decodeImage } from "@rive-app/webgl2";
import type { MascotActivity } from "../mascot/activity";
import type { ComposedLook, PictureSlot } from "../mascot/composeLook";

/** A picture as the animated file takes it; the player does not export the type. */
export type MascotPicture = Awaited<ReturnType<typeof decodeImage>>;

/** The animated file and what plays it. */
export interface MascotFiles {
  /** Packed with `gzip -9n`: hosts send a .riv as it is, at nearly three times the size. */
  animation: string;
  /** Rive's player: its code, and where its wasm is served from. The two must be of one build. */
  player: {
    code: Pick<
      typeof import("@rive-app/webgl2"),
      "Alignment" | "Fit" | "Layout" | "Rive" | "RuntimeLoader"
    >;
    wasm: string;
  };
}

/** What GAIA acts out and how it feels, by the animated file's own names. This player puts nothing in its hands, and writes no sign. */
export type Activity = Omit<
  MascotActivity,
  "app" | "dropped" | "paper" | "sign"
>;

export interface MascotHandle {
  act: (activity: Activity) => void;
  /** Where to look, each way from -1 to 1. */
  lookTowards: (x: number, y: number) => void;
  /** Put a look on: its colours, and the pictures that change; null takes one off. */
  wear: (
    look: ComposedLook,
    pictures: ReadonlyMap<PictureSlot, MascotPicture | null>,
  ) => void;
  /** Whether it moves; nobody sees it off screen. */
  run: (isRunning: boolean) => void;
  touch: (
    type: "mousedown" | "mouseup" | "mousemove" | "mouseout",
    at: { clientX: number; clientY: number },
  ) => void;
  /** Match the drawing to the canvas's size on the page. */
  resize: () => void;
  sleep: () => void;
}
