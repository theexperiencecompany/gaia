import {
  type AccessoryLayer,
  type AccessoryLook,
  MASCOT_ACCESSORIES,
  MASCOT_SKINS,
  type MascotColours,
} from "@/features/mascot/config/lookCatalog";
import {
  ACCESSORY_SLOTS,
  type AccessorySlot,
  DEFAULT_MASCOT,
  EYE_COLOURS,
  type MascotLook,
} from "@/features/mascot/config/mascot";
import { badgeName, NAME_BADGE } from "@/features/mascot/utils/badgeName";

/** The animated file's picture settings, each filled by one flattened picture. */
export type PictureSlot =
  | "skin"
  | "lookBack"
  | "lookBody"
  | "lookFace"
  | "lookTop";

/** A look as the animated file takes it. */
export interface ComposedLook {
  size: number;
  colours: MascotColours;
  eyeStyle: MascotLook["eye_style"];
  /** Whether something sits on its head, so snow and clouds make room. */
  hasHat: boolean;
  /** The pictures each setting stacks, bottom first. */
  pictures: Record<PictureSlot, string[]>;
}

const PICTURES = "/images/mascot";

const PICTURE_SLOT: Record<AccessoryLayer, PictureSlot> = {
  back: "lookBack",
  body: "lookBody",
  face: "lookFace",
  top: "lookTop",
};

/** The order accessories stack in, bottom first: something silly goes over everything. */
const STACK: readonly AccessorySlot[] = [
  "earwear",
  "headwear",
  "neckwear",
  "eyewear",
  "companion",
  "gag",
];

export const skinThumb = (skin: MascotLook["skin"]): string =>
  `${PICTURES}/skin/${skin}/thumb.webp`;

export const eyeThumb = (style: MascotLook["eye_style"]): string =>
  `${PICTURES}/eyes/${style}.webp`;

export const accessoryThumb = (slot: AccessorySlot, id: string): string =>
  `${PICTURES}/${slot}/${id}/thumb.webp`;

/** The looks one slot can hold, by id. */
export const accessoriesIn = (
  slot: AccessorySlot,
): Readonly<Record<string, AccessoryLook>> => MASCOT_ACCESSORIES[slot];

/** Turn a saved look into what the animated file needs to draw it. */
export function composeLook(look: MascotLook): ComposedLook {
  const skin = MASCOT_SKINS[look.skin];
  const eyes = EYE_COLOURS.find(({ id }) => id === look.eye_colour);
  const pictures: ComposedLook["pictures"] = {
    skin: [],
    lookBack: [],
    lookBody: [],
    lookFace: [],
    lookTop: [],
  };
  for (const layer of skin.layers) {
    const slot = layer === "shell" ? "skin" : PICTURE_SLOT[layer];
    pictures[slot].push(`${PICTURES}/skin/${look.skin}/${layer}.webp`);
  }
  for (const slot of STACK) {
    const id = look[slot];
    if (!id) continue;
    for (const layer of accessoriesIn(slot)[id].layers)
      pictures[PICTURE_SLOT[layer]].push(
        `${PICTURES}/${slot}/${id}/${layer}.webp`,
      );
  }
  if (look.gag === NAME_BADGE)
    pictures.lookTop.push(badgeName(look.name || DEFAULT_MASCOT.name));
  // Behind the ball the nearest thing is the skin's own back, then the companion, then the gag.
  pictures.lookBack.reverse();
  return {
    size: skin.size,
    colours: eyes
      ? {
          ...skin.colours,
          eyeRim: eyes.rim,
          eyeLight: eyes.light,
          eyeGlow: eyes.glow,
        }
      : skin.colours,
    eyeStyle: look.eye_style,
    hasHat: Boolean(look.headwear ?? look.gag),
    pictures,
  };
}

/** A look's identity: equal for two looks drawn the same. */
export const lookKey = (look: MascotLook): string =>
  [
    look.skin,
    look.eye_style,
    look.eye_colour ?? "",
    ...ACCESSORY_SLOTS.map(({ slot }) => look[slot] ?? ""),
    look.gag === NAME_BADGE ? look.name : "",
  ].join("|");
