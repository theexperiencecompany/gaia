import type { AppIconName } from "@/features/landing/components/home/gaias/AppIcon";

/** An app, or a GAIA where there is none. x is from the middle of the page and y from its top, in pixels. */
export interface InScene {
  app?: AppIconName;
  x: number;
  y: number;
  size: number;
  tilt: number;
}

export type Depth = "far" | "mid" | "near";

export type Scene = Readonly<Record<Depth, readonly InScene[]>>;

/** Few, so the headline wins at a glance. The two furthest out are for wide screens only. */
export const COMPUTER: Scene = {
  far: [
    { app: "notion", x: -612, y: 148, size: 34, tilt: 11 },
    { app: "telegram", x: 420, y: 128, size: 32, tilt: 9 },
    { app: "todoist", x: -846, y: 500, size: 36, tilt: -9 },
  ],
  mid: [
    { x: -628, y: 470, size: 62, tilt: -8 },
    { app: "slack", x: 498, y: 566, size: 56, tilt: 8 },
    { app: "whatsapp", x: 868, y: 452, size: 52, tilt: -8 },
  ],
  near: [
    { app: "mail", x: -486, y: 268, size: 84, tilt: 9 },
    { x: 590, y: 292, size: 108, tilt: 8 },
    { app: "calendar", x: -434, y: 592, size: 74, tilt: -8 },
  ],
};

export const TABLET: Scene = {
  far: [
    { app: "notion", x: -352, y: 128, size: 30, tilt: 10 },
    { app: "slack", x: 372, y: 392, size: 32, tilt: -9 },
  ],
  mid: [{ app: "calendar", x: -366, y: 414, size: 48, tilt: -8 }],
  near: [
    { app: "mail", x: -240, y: 214, size: 66, tilt: 9 },
    { x: 280, y: 178, size: 78, tilt: -8 },
  ],
};

/** A phone has room beside the big GAIA only. */
export const PHONE: Scene = {
  far: [{ app: "notion", x: -160, y: 112, size: 28, tilt: -10 }],
  mid: [{ app: "calendar", x: 132, y: 236, size: 38, tilt: 9 }],
  near: [
    { app: "mail", x: -136, y: 222, size: 54, tilt: 9 },
    { x: 172, y: 134, size: 64, tilt: -8 },
  ],
};
