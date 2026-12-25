import type { Mascot } from "@/features/mascot/types";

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

type EyeColour = NonNullable<Mascot["eye_colour"]>;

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

/** How a GAIA is drawn. Its name only shows on a name badge. */
export type MascotLook = Omit<Mascot, "name"> & Partial<Pick<Mascot, "name">>;

/** The GAIA a user has until they make it their own. */
export const DEFAULT_MASCOT: Mascot = {
  name: "GAIA",
  skin: "gaia",
  eye_style: "smooth",
};
