import type { Mascot } from "../api/generated";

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

/** The API refuses a longer name. */
export const MASCOT_NAME_MAX_LENGTH = 24;

type Accessories = Partial<Pick<Mascot, AccessorySlot>>;

/** Ready-made looks, each a skin and what goes with it; the eyes stay the user's own. */
export const OUTFITS: readonly ({
  label: string;
  skin: Mascot["skin"];
} & Accessories)[] = [
  {
    label: "Ronin",
    skin: "samurai",
    companion: "katana",
  },
  {
    label: "Night drive",
    skin: "neon-city",
    eyewear: "slim-shades",
    earwear: "studio-headphones",
  },
  {
    label: "Dragon lord",
    skin: "dragon-scale",
    earwear: "ram-horns",
    companion: "cape",
  },
  {
    label: "Space walk",
    skin: "astronaut",
    companion: "satellite",
  },
  {
    label: "Cosy",
    skin: "knit",
    headwear: "fisherman-beanie",
    neckwear: "chunky-scarf",
  },
  {
    label: "Angel",
    skin: "pearl",
    companion: "wings",
  },
  {
    label: "Forest spirit",
    skin: "moss-garden",
    headwear: "antlers",
    companion: "fireflies",
  },
  {
    label: "Cyber",
    skin: "stealth",
    eyewear: "cyber-visor",
    earwear: "retro-foam",
  },
  {
    label: "Festival",
    skin: "disco",
    headwear: "flower-crown",
    eyewear: "heart-shades",
  },
  {
    label: "Pole position",
    skin: "race-day",
    eyewear: "ski-goggles",
  },
  {
    label: "Koi keeper",
    skin: "koi-pond",
    companion: "koi-orbit",
  },
  {
    label: "Lift-off",
    skin: "magma",
    eyewear: "aviators",
    companion: "thrusters",
  },
  {
    label: "Deal with it",
    skin: "comic-print",
    headwear: "dad-cap",
    eyewear: "pixel-shades",
    neckwear: "gold-chain",
  },
  {
    label: "Old money",
    skin: "porcelain",
    eyewear: "cat-eye",
    neckwear: "pearls",
  },
  {
    label: "Monday",
    skin: "gaia",
    gag: "coffee-drip",
  },
  {
    label: "Abducted",
    skin: "dunes",
    gag: "ufo",
  },
  {
    label: "Vet visit",
    skin: "pearl",
    gag: "cone-of-shame",
  },
  {
    label: "Undercover",
    skin: "race-day",
    gag: "silly-disguise",
  },
  {
    label: "Cat person",
    skin: "gaia",
    eyewear: "wire-rounds",
    companion: "napping-cat",
  },
];
