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

/** The biggest are few and low on both sides, so the headline wins at a glance. The two furthest out are for wide screens only. */
export const COMPUTER: Scene = {
  far: [
    { app: "notion", x: -604, y: 214, size: 34, tilt: 11 },
    { x: 330, y: 716, size: 36, tilt: -8 },
    { app: "telegram", x: 476, y: 158, size: 32, tilt: 9 },
    { app: "github", x: 602, y: 534, size: 34, tilt: -10 },
    { app: "todoist", x: -846, y: 556, size: 36, tilt: -9 },
  ],
  mid: [
    { app: "drive", x: -312, y: 172, size: 48, tilt: -9 },
    { x: -588, y: 512, size: 62, tilt: -8 },
    { app: "whatsapp", x: 336, y: 262, size: 46, tilt: -8 },
    { app: "slack", x: 484, y: 632, size: 56, tilt: 8 },
    { x: 862, y: 486, size: 58, tilt: 9 },
  ],
  near: [
    { app: "mail", x: -486, y: 322, size: 84, tilt: 9 },
    { x: 570, y: 354, size: 106, tilt: 8 },
    { app: "calendar", x: -430, y: 656, size: 74, tilt: -8 },
  ],
};

export const TABLET: Scene = {
  far: [
    { app: "notion", x: -352, y: 164, size: 30, tilt: 10 },
    { x: -214, y: 640, size: 34, tilt: -8 },
    { app: "telegram", x: 158, y: 150, size: 28, tilt: 9 },
    { app: "slack", x: 356, y: 440, size: 32, tilt: -9 },
  ],
  mid: [
    { app: "calendar", x: -352, y: 470, size: 48, tilt: -8 },
    { app: "whatsapp", x: 268, y: 622, size: 44, tilt: 8 },
  ],
  near: [
    { app: "mail", x: -240, y: 262, size: 66, tilt: 9 },
    { x: 280, y: 226, size: 78, tilt: -8 },
  ],
};

/** A phone has room beside the big GAIA, and at the edges under the buttons. */
export const PHONE: Scene = {
  far: [
    { app: "notion", x: -160, y: 144, size: 28, tilt: -10 },
    { x: -164, y: 640, size: 30, tilt: 8 },
  ],
  mid: [
    { app: "calendar", x: 132, y: 256, size: 38, tilt: 9 },
    { app: "whatsapp", x: 164, y: 664, size: 36, tilt: -8 },
  ],
  near: [
    { app: "mail", x: -136, y: 250, size: 54, tilt: 9 },
    { x: 172, y: 166, size: 64, tilt: -8 },
  ],
};
