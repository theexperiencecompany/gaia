import type { Mascot } from "@shared/api/generated";

/** The places a GAIA can wear something, in the order the customiser lists them. */
export const ACCESSORY_SLOTS = [
  { slot: "gag", label: "Silly" },
  { slot: "headwear", label: "Hats" },
  { slot: "eyewear", label: "Glasses" },
  { slot: "earwear", label: "Ears" },
  { slot: "neckwear", label: "Neck" },
  { slot: "companion", label: "Extras" },
] as const;

export type AccessorySlot = (typeof ACCESSORY_SLOTS)[number]["slot"];

/** How its eyes can be drawn, as the customiser names them. */
export const EYE_STYLES: readonly {
  id: Mascot["eye_style"];
  label: string;
}[] = [
  { id: "smooth", label: "Normal" },
  { id: "pixel", label: "Pixelated" },
];

export type EyeColour = NonNullable<Mascot["eye_colour"]>;

/** What its eyes can glow in place of its skin's own colour: the outer rim, the light inside it and the glow around both. */
export const EYE_COLOURS: readonly {
  id: EyeColour;
  label: string;
  rim: string;
  light: string;
  glow: string;
}[] = [
  {
    id: "white",
    label: "White eyes",
    rim: "#e7eef8",
    light: "#f7f9fc",
    glow: "#dfe8f5",
  },
  {
    id: "blue",
    label: "Blue eyes",
    rim: "#4fcaff",
    light: "#c2edff",
    glow: "#14b8ff",
  },
  {
    id: "green",
    label: "Green eyes",
    rim: "#57e8a7",
    light: "#c5f7e1",
    glow: "#1fe08a",
  },
  {
    id: "amber",
    label: "Amber eyes",
    rim: "#ffc257",
    light: "#ffeac5",
    glow: "#ffae1f",
  },
  {
    id: "red",
    label: "Red eyes",
    rim: "#ff8377",
    light: "#ffd4d0",
    glow: "#ff5a4a",
  },
  {
    id: "pink",
    label: "Pink eyes",
    rim: "#ff7be2",
    light: "#ffd1f5",
    glow: "#ff4fd8",
  },
  {
    id: "violet",
    label: "Violet eyes",
    rim: "#b384ff",
    light: "#e5d4ff",
    glow: "#9a5bff",
  },
];

/** Every skin, in the groups the customiser folds them into. */
export const SKIN_GROUPS: readonly {
  label: string;
  skins: readonly Mascot["skin"][];
}[] = [
  {
    label: "Colours",
    skins: [
      "gaia",
      "snow",
      "titanium",
      "graphite",
      "black-gold",
      "cherry",
      "burgundy",
      "coral",
      "sunshine",
      "lime",
      "sage",
      "mint",
      "emerald",
      "teal",
      "sky",
      "midnight",
      "ultraviolet",
      "violet",
      "lavender",
      "orchid",
      "rose",
      "bubblegum",
    ],
  },
  {
    label: "Space",
    skins: [
      "mercury",
      "venus",
      "earth",
      "mars",
      "jupiter",
      "saturn",
      "uranus",
      "neptune",
      "sun",
      "moon",
      "nebula",
      "event-horizon",
      "astronaut",
    ],
  },
  {
    label: "Nature",
    skins: [
      "koi-pond",
      "aurora",
      "moss-garden",
      "great-wave",
      "deep-sea",
      "dragon-scale",
      "magma",
      "agate",
      "golden-hour",
      "dunes",
    ],
  },
  {
    label: "Materials",
    skins: [
      "chrome",
      "pearl",
      "clear-shell",
      "porcelain",
      "kintsugi",
      "stained-glass",
      "terrazzo",
      "knit",
      "disco",
    ],
  },
  {
    label: "Styles",
    skins: [
      "samurai",
      "neon-city",
      "stealth",
      "race-day",
      "comic-print",
      "blueprint",
      "contour-map",
      "guilloche",
      "thermal",
    ],
  },
];

/** How a GAIA is drawn. Its name only shows on a name badge. */
export type MascotLook = Omit<Mascot, "name"> & Partial<Pick<Mascot, "name">>;

/** The GAIA a user has until they make it their own. */
export const DEFAULT_MASCOT: Mascot = {
  name: "GAIA",
  skin: "gaia",
  eye_style: "smooth",
};

/** GAIA beside its messages: a little taller than a one-line bubble (40px). Matches `--spacing-avatar`. */
export const AVATAR_BALL_PX = 46;

/** The API refuses a longer name. */
export const MASCOT_NAME_MAX_LENGTH = 24;

export const MASCOT_SETTINGS_PATH = "/settings/gaia";
