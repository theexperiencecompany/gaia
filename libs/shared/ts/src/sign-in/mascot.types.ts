import type { decodeImage } from "@rive-app/webgl2";
import type { MascotActivity } from "../mascot/activity";
import type { ComposedLook, PictureSlot } from "../mascot/composeLook";

declare global {
  interface Window {
    /** Downloads of GAIA's files that the page's HTML started, by full address. */
    gaiaFiles?: Record<string, Promise<Response>> | undefined;
  }
}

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
  /** Draw through the one WebGL context all of them share: browsers drop contexts past a handful. */
  sharesContext?: boolean;
}

/** What GAIA acts out and how it feels, by the animated file's own names. `HandsFullActivity` adds what it holds; nothing falls in from above and it writes no sign. */
export type Activity = Omit<
  MascotActivity,
  "app" | "dropped" | "paper" | "sign"
>;

/** An act with something in its hands: an app's logo, or a paper to read. */
export type HandsFullActivity = Activity &
  Pick<MascotActivity, "app" | "paper">;

export interface MascotHandle {
  act: (activity: Activity) => void;
  /** How it holds what it is given: `size` across on a ball of 400, turned over `turns` times. */
  grip: (how: { size: number; turns: number; mood: string }) => void;
  /** Put a picture in its hands; null empties them. */
  give: (picture: MascotPicture | null) => void;
  /** Being picked up: `rush` is how fast it flies, 0 to 1, and `tumble` how far it is turned over. */
  carry: (how: { isHeld: boolean; rush: number; tumble: number }) => void;
  /** How loud the voice it listens to is, 0 to 1: its eyes are bars that follow it. */
  hear: (level: number) => void;
  /** The hour on the clock: woken at night, it is grumpy. */
  tellTime: (hour: number) => void;
  /** Hear of every face it puts on, by the animated file's own name, the one a click gave it included. */
  onFeeling: (listener: (mood: string) => void) => void;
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
