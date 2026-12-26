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

/** Few and large in front, many and small behind. All of them leave the words, the buttons and the big GAIA alone. */
export const COMPUTER: Scene = {
  far: [
    { app: "telegram", x: -616, y: 124, size: 32, tilt: 11 },
    { app: "zoom", x: -226, y: 128, size: 28, tilt: -6 },
    { app: "asana", x: -396, y: 330, size: 30, tilt: -9 },
    { app: "imessage", x: -650, y: 596, size: 34, tilt: 9 },
    { x: -330, y: 634, size: 38, tilt: -8 },
    { app: "airtable", x: 202, y: 196, size: 28, tilt: -9 },
    { app: "hubspot", x: 470, y: 108, size: 32, tilt: 8 },
    { app: "trello", x: 398, y: 336, size: 30, tilt: 12 },
    { x: 690, y: 366, size: 40, tilt: 8 },
    { app: "teams", x: 306, y: 646, size: 30, tilt: 8 },
    { app: "trello", x: -836, y: 214, size: 32, tilt: -10 },
    { app: "todoist", x: 858, y: 596, size: 32, tilt: 10 },
  ],
  mid: [
    { app: "github", x: -340, y: 170, size: 50, tilt: -10 },
    { app: "notion", x: -430, y: 556, size: 54, tilt: -8 },
    { x: -700, y: 330, size: 62, tilt: 9 },
    { app: "whatsapp", x: 326, y: 172, size: 48, tilt: 10 },
    { app: "discord", x: 636, y: 590, size: 52, tilt: 9 },
    { app: "figma", x: 742, y: 178, size: 48, tilt: -8 },
    { app: "instagram", x: -822, y: 520, size: 54, tilt: 8 },
    { x: 868, y: 380, size: 60, tilt: -9 },
  ],
  near: [
    { app: "mail", x: -508, y: 218, size: 80, tilt: 9 },
    { x: -566, y: 448, size: 112, tilt: -7 },
    { x: 556, y: 246, size: 106, tilt: 8 },
    { app: "slack", x: 520, y: 446, size: 78, tilt: -8 },
    { app: "calendar", x: 424, y: 588, size: 74, tilt: 7 },
  ],
};

export const TABLET: Scene = {
  far: [
    { app: "zoom", x: -168, y: 118, size: 28, tilt: -9 },
    { app: "airtable", x: 158, y: 112, size: 26, tilt: 9 },
    { app: "telegram", x: -372, y: 104, size: 30, tilt: 10 },
    { x: 392, y: 118, size: 34, tilt: -8 },
    { app: "trello", x: -350, y: 456, size: 28, tilt: 10 },
    { app: "hubspot", x: 372, y: 476, size: 30, tilt: -9 },
  ],
  mid: [
    { app: "notion", x: -366, y: 338, size: 48, tilt: -9 },
    { app: "whatsapp", x: 382, y: 330, size: 46, tilt: 10 },
    { x: -452, y: 226, size: 54, tilt: 8 },
    { app: "discord", x: 458, y: 236, size: 46, tilt: 8 },
  ],
  near: [
    { app: "mail", x: -248, y: 212, size: 66, tilt: 9 },
    { x: 262, y: 196, size: 84, tilt: -8 },
  ],
};

/** A phone has room beside the big GAIA only: some of these are cut by the edge of the screen. */
export const PHONE: Scene = {
  far: [
    { app: "trello", x: -98, y: 100, size: 24, tilt: -9 },
    { app: "hubspot", x: 98, y: 98, size: 24, tilt: 10 },
    { x: -188, y: 174, size: 30, tilt: 8 },
    { app: "telegram", x: 180, y: 226, size: 26, tilt: -10 },
  ],
  mid: [
    { app: "notion", x: -162, y: 116, size: 38, tilt: -10 },
    { app: "slack", x: 116, y: 230, size: 38, tilt: 9 },
  ],
  near: [
    { app: "mail", x: -134, y: 228, size: 54, tilt: 9 },
    { x: 170, y: 142, size: 66, tilt: -8 },
  ],
};
